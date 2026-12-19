import { Button, Skeleton, TextInput } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps } from "recharts";

import type { EarningsData, EarningsRange, Money } from "../../api/earnings";
import { Panel } from "../../components/ui/Panel";
import { RangePicker } from "../../components/ui/RangePicker";
import type { Language } from "../../i18n";
import { formatDay, formatMoney, isLoss } from "../../lib/format";
import { POOL_KEY } from "../../api/home";
import { addDecimals, AXIS_TICK } from "../../lib/figures";
import { shortDay } from "./shared";

export type Basis = "gross" | "net";
export type Layout = "split" | "combined";
/** The one line of the combined view. */
export const COMBINED = "__sum";

export interface ChartRow { day: string; values: Record<string, number> }
export interface ChartLine { key: string; name: string; color: string }

/** The chart's points: each shown series' figure a day, before or after electricity, or their sum
 *  a day when combined. A series with no figure that day counts as nothing earned. */
export function chartRows(daily: EarningsData["daily"], keys: string[], basis: Basis, layout: Layout): ChartRow[] {
  return daily.map((d) => {
    const source = d[basis] ?? {};
    const values: Record<string, number> = {};
    if (layout === "combined") values[COMBINED] = Number(addDecimals(keys.map((k) => source[k] ?? "0")));
    else for (const k of keys) values[k] = Number(source[k] ?? 0);
    return { day: d.day, values };
  });
}

/** «الإجمالي الظاهر»: the server's period total of each shown series, added up (a series the totals
 *  leave out adds its days). */
export function visibleTotal(data: EarningsData, keys: string[], basis: Basis): Money {
  return addDecimals(keys.map((k) => data.totals[basis]?.[k] ?? addDecimals(data.daily.map((d) => d[basis]?.[k] ?? "0"))));
}

const COMBINED_COLOR = "var(--gp-accent)";

/** Any day of the period by keyboard too: a click on the chart is a mouse's only. */
function DayPicker({ from, to, onDay }: { from: string | undefined; to: string | undefined; onDay: (day: string) => void }) {
  const { t } = useTranslation();
  const [day, setDay] = useState("");
  if (!from || !to) return null;
  const ok = /^\d{4}-\d{2}-\d{2}$/.test(day) && day >= from && day <= to;
  const submit = (e: FormEvent) => { e.preventDefault(); if (ok) onDay(day); };
  return (
    <form className="earn-day-pick" onSubmit={submit} aria-label={t("earningsPage.chart.open_day")}>
      <TextInput type="date" size="sm" dir="ltr" label={t("earningsPage.chart.pick_day")} value={day} min={from} max={to}
        onChange={(e) => setDay(e.currentTarget.value)} />
      <Button type="submit" size="sm" variant="default" disabled={!ok}>{t("earningsPage.chart.open_day")}</Button>
    </form>
  );
}

/** «أداء الأجهزة»: one line per machine shown (or their sum), a day per point, over the chosen
 *  period (its picker sits with the chart's own) and the page's machines; before or after
 *  electricity. The shown total sits on the far side. Clicking a day opens its detail. */
export function PerformanceChart({ data, keys, lines, onDay, range }: {
  data: EarningsData | undefined;
  /** The series the filter shows, in the series' order. */
  keys: string[];
  /** Name and colour of every series of the side. */
  lines: ChartLine[];
  onDay: (day: string) => void;
  /** The period of the chart (and of the export). */
  range: { value: EarningsRange; onChange: (r: EarningsRange) => void; options: { value: EarningsRange; label: string }[] };
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const reduceMotion = useReducedMotion();
  const [basis, setBasis] = useState<Basis>("gross");
  const [layout, setLayout] = useState<Layout>("split");
  const money = (v: string) => formatMoney(v, lang);

  // The shared costs are no machine and earn nothing: no flat line of theirs before electricity.
  const shown = lines.filter((l) => keys.includes(l.key) && (basis === "net" || l.key !== POOL_KEY));
  const machines = shown.filter((l) => l.key !== POOL_KEY).length;
  const drawn: ChartLine[] = layout === "combined"
    ? [{ key: COMBINED, name: t("earningsPage.chart.combined_legend", { count: machines }), color: COMBINED_COLOR }]
    : shown;
  const rows = data ? chartRows(data.daily, keys, basis, layout) : [];
  const total = data && shown.length ? visibleTotal(data, keys, basis) : null;
  const negative = rows.some((r) => Object.values(r.values).some((v) => v < 0));

  const renderTooltip = ({ active, payload }: TooltipContentProps) => {
    const row = active ? (payload?.[0]?.payload as ChartRow | undefined) : undefined;
    if (!row) return null;
    const items = drawn.map((l) => ({ ...l, value: row.values[l.key] ?? 0 })).sort((a, b) => b.value - a.value);
    const sum = items.reduce((s, x) => s + x.value, 0).toFixed(8);
    return (
      <div className="gp-tip earn-tip" dir={i18n.dir()}>
        <div className="earn-tip-head">{formatDay(row.day, lang)} · <b className="gp-num" data-negative={isLoss(sum) || undefined}>{money(sum)}</b></div>
        {layout === "split" && items.length > 1 && (
          <ul>
            {items.slice(0, 8).map((x) => (
              <li key={x.key}><span className="gp-swatch" style={{ background: x.color }} aria-hidden />{x.name}<b className="gp-num">{money(x.value.toFixed(8))}</b></li>
            ))}
          </ul>
        )}
      </div>
    );
  };

  let body;
  if (!data) body = <Skeleton height={280} radius="md" />;
  else if (data.series.length === 0) body = <p className="earn-empty">{t("earningsPage.chart.empty")}</p>;
  else if (shown.length === 0) body = <p className="earn-empty">{t("earningsPage.chart.pick")}</p>;
  else {
    body = (
      <>
        <ul className="gp-legend" aria-label={t("earningsPage.chart.title")}>
          {drawn.map((l) => (
            <li key={l.key}><span className="gp-swatch" style={{ background: l.color }} aria-hidden />{l.name}</li>
          ))}
        </ul>
        <div className="earn-chart" dir="ltr" role="img"
          aria-label={t("earningsPage.chart.aria", { count: machines, amount: total ? money(total) : "" })}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}
              onClick={(state) => { if (state?.activeLabel) onDay(String(state.activeLabel)); }}>
              <CartesianGrid vertical={false} stroke="var(--gp-grid)" />
              <XAxis dataKey="day" tickFormatter={shortDay} tick={AXIS_TICK} tickLine={false} axisLine={false} minTickGap={18} />
              <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={56}
                tickFormatter={(v: number) => formatMoney(String(v), lang, Number.isInteger(v) ? 0 : 2)} />
              {negative && <ReferenceLine y={0} stroke="var(--gp-muted)" />}
              <Tooltip content={renderTooltip} isAnimationActive={false} cursor={{ stroke: "var(--gp-muted)", strokeDasharray: "3 3" }} />
              {drawn.map((l) => (
                <Line key={l.key} name={l.name} dataKey={(r: ChartRow) => r.values[l.key] ?? 0} type="monotone" stroke={l.color}
                  strokeWidth={2} dot={rows.length <= 31 ? { r: 2 } : false} activeDot={{ r: 4 }} isAnimationActive={!reduceMotion} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
        <p className="gp-hint earn-chart-hint">{t("earningsPage.chart.day_hint")}</p>
        <DayPicker from={data.daily[0]?.day} to={data.daily.at(-1)?.day} onDay={onDay} />
      </>
    );
  }

  return (
    <Panel eyebrow={t("earningsPage.chart.eyebrow")} title={t("earningsPage.chart.title")} className="earn-perf"
      actions={
        <div className="earn-total" role="group" aria-label={t("earningsPage.chart.total")}>
          <span>{t("earningsPage.chart.total")}</span>
          <b className="gp-num" data-negative={(total !== null && isLoss(total)) || undefined}>{total === null ? "—" : money(total)}</b>
          {data && <small>{t("earningsPage.chart.days", { count: data.daily.length })}</small>}
        </div>
      }>
      <div className="earn-perf-tools">
        <RangePicker<EarningsRange> label={t("earningsPage.range.label")} value={range.value} onChange={range.onChange} options={range.options} />
        <span className="earn-perf-gap" aria-hidden />
        <RangePicker<Layout> label={t("earningsPage.chart.layout")} value={layout} onChange={setLayout}
          options={[{ value: "split", label: t("earningsPage.chart.split") }, { value: "combined", label: t("earningsPage.chart.combined") }]} />
        <RangePicker<Basis> label={t("earningsPage.chart.basis")} value={basis} onChange={setBasis}
          options={[{ value: "gross", label: t("earningsPage.chart.gross") }, { value: "net", label: t("earningsPage.chart.net") }]} />
      </div>
      {body}
    </Panel>
  );
}
