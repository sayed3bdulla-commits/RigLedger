import { Skeleton, UnstyledButton } from "@mantine/core";
import { IconArrowDown, IconArrowUp, IconArrowsSort } from "@tabler/icons-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { EarningsData, EarningsMachine } from "../../api/earnings";
import type { HomeView } from "../../api/home";
import type { DeviceNow } from "../../api/integrations";
import { EstimateTag } from "../../components/EstimateTag";
import { Panel } from "../../components/ui/Panel";
import { SourceTag, StatusDot } from "../../components/ui/StatusDot";
import type { Language } from "../../i18n";
import { formatMoney, isLoss, kwhUnit, locale, ltr } from "../../lib/format";
import { formatNumber, formatRate, n, percent, rateIsEstimate } from "./shared";

type SortBy = "name" | "net";
type Sort = { by: SortBy; dir: "asc" | "desc" } | null;

/** The rows in the order asked: by name (A→Z first) or by the 30 days' net (best first); the
 *  server's order (the series' order) until a heading is clicked. */
export function sortMachines(rows: EarningsMachine[], sort: Sort, lang: Language): EarningsMachine[] {
  if (!sort) return rows;
  const sign = sort.dir === "asc" ? 1 : -1;
  const collator = new Intl.Collator(locale(lang), { numeric: true });
  return [...rows].sort((a, b) => sign * (sort.by === "name" ? collator.compare(a.name, b.name) : n(a.net_30) - n(b.net_30)));
}

/** «أجهزتك»: one row per card (GPU) or machine (ASIC) with its colour, source, state, rate now,
 *  income over 24 hours, 7 and 30 days, the 30 days' electricity, net and uptime. A row opens its
 *  machine's window. A machine with no figures yet (just added) follows at the end, so its window
 *  stays in reach. Scrolls sideways on a phone. */
export function MachinesPanel({ data, home, failed, devices, colorOf, onOpen }: {
  data: EarningsData | undefined;
  /** Says which machines' rate now is an estimate, and where it came from. */
  home: HomeView | undefined;
  /** The earnings could not be read: the machines still list, from their readings. */
  failed: boolean;
  /** This side's machines as they report now. */
  devices: DeviceNow[];
  colorOf: (key: string) => string | undefined;
  onOpen: (deviceId: number) => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [sort, setSort] = useState<Sort>(null);
  const money = (v: string) => formatMoney(v, lang);
  const rows = sortMachines(data?.machines ?? [], sort, lang);
  const listed = new Set(rows.map((m) => m.device_id));
  const extra = data || failed ? devices.filter((d) => !listed.has(d.id)) : [];

  const rateOf = (m: EarningsMachine) => {
    if (m.per_hour === null) return "—";
    const id = String(m.device_id);
    const hashrate = !!home?.machine_per_day_estimate?.includes(id);
    return (
      <>
        <span className="gp-num">{formatRate(m.per_hour, lang)}</span>
        {(hashrate || rateIsEstimate(m)) && <EstimateTag source={hashrate ? home?.machine_per_day_estimate_source?.[id] : null} />}
      </>
    );
  };

  const sortBy = (by: SortBy) => setSort((s) => (s?.by === by
    ? { by, dir: s.dir === "asc" ? "desc" : "asc" }
    : { by, dir: by === "net" ? "desc" : "asc" }));
  const ariaSort = (by: SortBy) => (sort?.by === by ? (sort.dir === "asc" ? "ascending" : "descending") : "none");
  const sortHead = (by: SortBy, label: string) => {
    const Icon = sort?.by !== by ? IconArrowsSort : sort.dir === "asc" ? IconArrowUp : IconArrowDown;
    return (
      <th scope="col" aria-sort={ariaSort(by)}>
        <UnstyledButton className="earn-sort" title={t("earningsPage.table.sort", { name: label })} onClick={() => sortBy(by)}>
          {label}<Icon size={13} stroke={1.8} aria-hidden />
        </UnstyledButton>
      </th>
    );
  };
  const nameCell = (deviceId: number, name: string, color: string | undefined): ReactNode => (
    <th scope="row" className="earn-name">
      <span className="earn-name-in">
        <span className="earn-dot" style={color ? { background: color } : undefined} aria-hidden />
        <UnstyledButton className="earn-open" aria-haspopup="dialog" onClick={(e) => { e.stopPropagation(); onOpen(deviceId); }}>{name}</UnstyledButton>
      </span>
    </th>
  );

  return (
    <Panel eyebrow={t("earningsPage.table.eyebrow")} title={t("earningsPage.table.title")} hint={t("earningsPage.table.hint")} className="earn-machines">
      {!data && !failed ? <Skeleton height={120} radius="md" /> : rows.length + extra.length === 0 ? (
        <p className="earn-empty">{t("earningsPage.table.none")}</p>
      ) : (
        <div className="gp-table-wrap">
          <table className="gp-table earn-table" aria-label={t("earningsPage.table.title")}>
            <thead>
              <tr>
                {sortHead("name", t("earningsPage.table.machine"))}
                <th scope="col">{t("earningsPage.table.source")}</th>
                <th scope="col">{t("earningsPage.table.state")}</th>
                <th scope="col">{t("earningsPage.table.per_hour")}</th>
                <th scope="col">{t("earningsPage.table.d1")}</th>
                <th scope="col">{t("earningsPage.table.d7")}</th>
                <th scope="col">{t("earningsPage.table.d30")}</th>
                <th scope="col">{t("earningsPage.table.electricity")}</th>
                {sortHead("net", t("earningsPage.table.net"))}
                <th scope="col">{t("earningsPage.table.uptime")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((m) => (
                <tr key={m.key} className="earn-tr" onClick={() => onOpen(m.device_id)}>
                  {nameCell(m.device_id, m.name, colorOf(m.key))}
                  <td><SourceTag source={m.source} coin={m.coin} /></td>
                  <td><StatusDot state={m.state} /></td>
                  <td>{rateOf(m)}</td>
                  <td><span className="gp-num">{money(m.d1)}</span></td>
                  <td><span className="gp-num">{money(m.d7)}</span></td>
                  <td><span className="gp-num">{money(m.d30)}</span></td>
                  <td>
                    <span className="gp-num">{money(m.electricity_30)}</span>
                    <small className="earn-sub">{ltr(`${formatNumber(m.kwh_30, lang, 1)} ${kwhUnit(lang)}`)}</small>
                  </td>
                  <td className="earn-net" data-negative={isLoss(m.net_30) || undefined}><span className="gp-num">{money(m.net_30)}</span></td>
                  <td>{percent(m.uptime_pct)}</td>
                </tr>
              ))}
              {extra.map((d) => (
                <tr key={`device-${d.id}`} className="earn-tr" data-extra onClick={() => onOpen(d.id)}>
                  {nameCell(d.id, d.name, undefined)}
                  <td><SourceTag source="none" /></td>
                  <td>{d.telemetry_at ? <StatusDot state={d.telemetry_fresh ? "idle" : "stopped"} /> : <span className="gp-hint">{t("earningsPage.table.waiting")}</span>}</td>
                  <td colSpan={7} className="gp-hint">—</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Panel>
  );
}
