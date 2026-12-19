import { Alert, Button, Menu } from "@mantine/core";
import { IconChevronDown, IconDownload } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";

import { EARNINGS_RANGES, earningsApi, type EarningsData, type EarningsRange } from "../../api/earnings";
import { ApiError } from "../../api/client";
import { homeApi, POOL_KEY } from "../../api/home";
import { intApi } from "../../api/integrations";
import { partnersApi } from "../../api/partners";
import { KpiCard } from "../../components/ui/KpiCard";
import { PageHeader } from "../../components/ui/PageHeader";
import { useSeriesColor } from "../../components/ui/series";
import type { Language } from "../../i18n";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import { REFRESH_MS } from "../../lib/figures";
import { errorMessage, formatMoney, isLoss } from "../../lib/format";
import { useSection } from "../../section";
import { AddMachineButton } from "../devices/AddMachine";
import { AlertsPanel, onSide, useSideAlerts } from "../devices/AlertsPanel";
import { MachineModal } from "../devices/MachineDrawer";
import { CloreKeyWarning } from "../devices/RentalParts";
import { DayDetail } from "../reports/DayDetail";
import { Consistency } from "./Consistency";
import { ElectricityCard } from "./ElectricityCard";
import { MachinePicker, normalizePick, parsePick } from "./MachinePicker";
import { MachinesPanel } from "./MachinesPanel";
import { PerformanceChart } from "./PerformanceChart";
import { Projections } from "./Projections";
import { RecordsAndTools } from "./RecordsAndTools";
import { DEFAULT_RANGE, EXPORT_FORMATS, exportHref, formatRate, n, rateIsEstimate, type ExportFormat } from "./shared";

// The home view gives the machine window its day rate and modes: the same key as
// everywhere, so one cache.
const HOME_DAYS = 30;

/** «الأرباح والأجهزة» (`/earnings`, spec.md "Page 2"): one machine choice at the top that every
 *  figure under it follows (the strip, the chart, the projections, the 30 days, the table and the
 *  electricity; kept in the address as `?devices=`), the chart with its period, every machine in a
 *  table that opens its window, and the rarely used tools folded at the bottom. Figures from
 *  GET /api/earnings, asked for the chosen machines only. */
export function EarningsPage() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { section } = useSection();
  const gpu = section === "gpu";
  const colorOf = useSeriesColor();
  const [range, setRange] = useState<EarningsRange>(DEFAULT_RANGE);
  const [params, setParams] = useSearchParams();
  const [openId, setOpenId] = useState<number | null>(null);
  const [detailDay, setDetailDay] = useState<string | null>(null);

  // Keep the figures while another period or choice loads, but never show one side's under the other.
  const sameSide = <T,>(prev: T | undefined, prevQuery: { queryKey: readonly unknown[] } | undefined) =>
    (prevQuery?.queryKey[1] === section ? prev : undefined);
  // The whole side's reply names the machines to choose from; it is the page's own read while all
  // are shown, and read once more only when the period changes while some are picked.
  const side = useQuery({
    queryKey: ["earnings", section, range, ""], queryFn: () => earningsApi.view(section, range), placeholderData: sameSide,
  });
  const choices = (side.data?.series ?? []).filter((s) => s.key !== POOL_KEY);
  const asked = parsePick(params.get("devices"));
  // Keys of the other side, or of a machine gone, are dropped once the side's machines are known.
  const picked = side.data ? normalizePick(asked, choices) : asked;
  const ready = picked.length === 0 || !!side.data || !!side.error;
  const earnings = useQuery({
    queryKey: ["earnings", section, range, picked.join(",")], queryFn: () => earningsApi.view(section, range, picked),
    enabled: ready, refetchInterval: REFRESH_MS, placeholderData: sameSide,
  });
  const pick = (keys: string[]) => setParams((p) => {
    const next = new URLSearchParams(p);
    if (keys.length) next.set("devices", keys.join(","));
    else next.delete("devices");
    return next;
  }, { replace: true });
  const mon = useQuery({ queryKey: ["int", "monitoring"], queryFn: intApi.monitoring, refetchInterval: REFRESH_MS });
  const home = useQuery({
    queryKey: ["dashboard", "home", section, HOME_DAYS], queryFn: () => homeApi.view(section, HOME_DAYS),
    refetchInterval: REFRESH_MS,
    placeholderData: (prev, prevQuery) => (prevQuery?.queryKey[2] === section ? prev : undefined),
  });
  const partners = useQuery({ queryKey: ["partners", "list"], queryFn: partnersApi.partners, enabled: detailDay !== null });
  const { shown: alerts } = useSideAlerts(section, mon.data?.devices);

  const data: EarningsData | undefined = earnings.data;
  const devices = (mon.data?.devices ?? []).filter((d) => onSide(d, section));
  const openDevice = devices.find((d) => d.id === openId) ?? null;
  const openAlerts = (alerts ?? []).filter((a) => !a.resolved_at);
  const filtered = picked.length > 0;
  // A machine keeps the colour it has among all the side's, whichever are picked.
  const indexOf = new Map((side.data?.series ?? []).map((s) => [s.key, s.index]));
  const colorFor = (key: string, index: number) => colorOf(indexOf.get(key) ?? index);
  const series = (data?.series ?? []).filter((s) => !filtered || s.key === POOL_KEY || picked.includes(s.key));
  const nameOf = (key: string, name: string) => (key === POOL_KEY ? t("earningsPage.pool") : name);
  const lines = series.map((s) => ({ key: s.key, name: nameOf(s.key, s.name), color: colorFor(s.key, s.index) }));
  const visible = series.map((s) => s.key);
  const unknown = earnings.error instanceof ApiError && earnings.error.code === "unknown_device";
  const money = (v: string | null | undefined) => (v === null || v === undefined ? null : formatMoney(v, lang));
  const perDay = (total: string | undefined, days: number) => (total === undefined ? undefined : formatMoney((n(total) / days).toFixed(8), lang));
  const kpis = data?.kpis;
  const loading = !data && !earnings.error;
  // The rate now counts a busy Salad machine at Salad's average for its card: an estimate. (Nothing
  // is estimated from a hashrate any more.)
  const rateEstimate = !!data?.machines.some(rateIsEstimate);
  const fileOf = (format: ExportFormat) => exportHref(range, section, earnings.data, lang, format);

  return (
    <div className="earn" aria-busy={earnings.isPlaceholderData || undefined}>
      <PageHeader eyebrow={t("earningsPage.eyebrow")} title={t("earningsPage.title")} subtitle={t("earningsPage.subtitle")}
        actions={<>
          <Menu position="bottom-end" withinPortal>
            <Menu.Target>
              <Button variant="default" disabled={!fileOf("csv")} leftSection={<IconDownload size={16} aria-hidden />}
                rightSection={<IconChevronDown size={14} aria-hidden />}>
                {t("earningsPage.export.button")}
              </Button>
            </Menu.Target>
            <Menu.Dropdown>
              {EXPORT_FORMATS.map((f) => <Menu.Item key={f} component="a" href={fileOf(f)} download>{t(`earningsPage.export.${f}`)}</Menu.Item>)}
            </Menu.Dropdown>
          </Menu>
          <AddMachineButton />
        </>} />
      {gpu && <CloreKeyWarning />}
      <MachinePicker machines={choices.map((s) => ({ key: s.key, name: s.name, color: colorFor(s.key, s.index) }))} value={picked} onChange={pick} />
      {unknown ? (
        <Alert color="warn" variant="light" role="alert">
          {t("earningsPage.scope.unknown")} <Button size="compact-sm" variant="subtle" onClick={() => pick([])}>{t("earningsPage.scope.reset")}</Button>
        </Alert>
      ) : earnings.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, earnings.error)}</Alert>}
      {/* Said, not hidden: without these the unlisted machines, the alerts and the window's day rate go missing. */}
      <ErrorAlert error={mon.error} title={t("earningsPage.errors.monitoring")} />
      <ErrorAlert error={home.error} title={t("earningsPage.errors.home")} />

      <section className="gp-kpis earn-kpis" aria-label={t("earningsPage.kpi.strip")}>
        <KpiCard label={t("earningsPage.kpi.per_hour")} accent="blue" loading={loading} value={kpis?.per_hour ? formatRate(kpis.per_hour, lang) : null}
          estimate={kpis?.per_hour ? rateEstimate : false}
          sub={kpis?.per_hour ? t("earningsPage.kpi.per_hour_sub", { amount: formatMoney((n(kpis.per_hour) * 24).toFixed(8), lang) }) : undefined} />
        <KpiCard label={t("earningsPage.kpi.d1")} accent="green" loading={loading} value={money(kpis?.d1)} sub={t("earningsPage.kpi.before")} />
        <KpiCard label={t("earningsPage.kpi.d7")} accent="green" loading={loading} value={money(kpis?.d7)}
          sub={kpis && t("earningsPage.kpi.avg_day", { amount: perDay(kpis.d7, 7) })} />
        <KpiCard label={t("earningsPage.kpi.d30")} accent="green" loading={loading} value={money(kpis?.d30)}
          sub={kpis && t("earningsPage.kpi.avg_day", { amount: perDay(kpis.d30, 30) })} />
        <KpiCard label={t("earningsPage.kpi.lifetime")} accent="violet" loading={loading} value={money(kpis?.lifetime)} sub={t("earningsPage.kpi.before")} />
        <KpiCard label={t("earningsPage.kpi.net_day")} accent="amber" loading={loading} value={money(kpis?.net_per_day)}
          negative={isLoss(kpis?.net_per_day)} sub={t("earningsPage.kpi.after")} />
      </section>

      {openAlerts.length > 0 && <div className="earn-alerts"><AlertsPanel devices={mon.data?.devices} /></div>}

      <PerformanceChart data={data} keys={visible} lines={lines} onDay={setDetailDay}
        range={{ value: range, onChange: setRange, options: EARNINGS_RANGES.map((r) => ({ value: r, label: t(`earningsPage.range.${r}`) })) }} />

      <Projections data={data?.projections} />
      <Consistency data={data?.consistency} onDay={setDetailDay} />

      <MachinesPanel data={data} failed={!!earnings.error && !data} devices={filtered ? [] : devices}
        colorOf={(key) => { const s = series.find((x) => x.key === key); return s ? colorFor(s.key, s.index) : undefined; }}
        onOpen={setOpenId} />

      <ElectricityCard data={data?.electricity} section={section} filtered={filtered} />

      <RecordsAndTools section={section} devices={mon.data?.devices} alertsAbove={openAlerts.length > 0} />

      <MachineModal device={openDevice} data={home.data} section={section} onClose={() => setOpenId(null)} />
      <DayDetail day={detailDay} kind={section} partners={partners.data ?? []} partnerId={null} onClose={() => setDetailDay(null)} />
    </div>
  );
}
