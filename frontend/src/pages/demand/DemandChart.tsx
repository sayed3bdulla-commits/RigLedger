import { Alert, Skeleton } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Bar, CartesianGrid, Cell, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis, type DotItemDotProps, type TooltipContentProps } from "recharts";

import { ApiError } from "../../api/client";
import { saladApi, type DemandRange } from "../../api/salad";
import { Panel } from "../../components/ui/Panel";
import { RangePicker } from "../../components/ui/RangePicker";
import type { Language } from "../../i18n";
import { AXIS_TICK } from "../../lib/figures";
import { errorMessage, formatDateTime, formatMoney, ltr } from "../../lib/format";
import { axisTime, chartRows, historyShort, hourMoney, LOW_PATTERN, RANGES, TIER_COLOR, tierWord, type ChartRow } from "./shared";

const AVG = "var(--gp-violet)";
const TOP = "var(--gp-accent)";

/** «الطلب وفرصة الربح»: Salad's demand for one GPU class as bars coloured by its tier, with what a
 *  chef earned an hour on average (and the top 25%), from the readings the panel kept. */
export function DemandChart({ gpu, name }: { gpu: string; name: string }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [range, setRange] = useState<DemandRange>("7d");
  const q = useQuery({ queryKey: ["salad", "demand", gpu, range], queryFn: () => saladApi.demand(gpu, range), staleTime: 300_000 });
  // A class never read by the panel answers 404: nothing stored yet.
  const missing = q.error instanceof ApiError && q.error.status === 404;
  const points = q.data?.points ?? [];
  const rows = chartRows(points, range);
  // The tier is in the tooltip for a mouse; a screen reader gets the latest one in the chart's name.
  const latest = [...rows].reverse().find((r) => r.pct !== null);
  const latestText = latest ? ` ${t("demandPage.chart.aria_latest", { pct: `${Math.round(latest.pct!)}/100`, tier: tierWord(t, latest.tier) })}` : "";

  const renderTooltip = ({ active, payload }: TooltipContentProps) => {
    const row = active ? (payload?.[0]?.payload as (ChartRow & { i: number }) | undefined) : undefined;
    if (!row?.at) return null;
    return (
      <div className="gp-tip dm-tip" dir={i18n.dir()}>
        <div className="dm-tip-head">{formatDateTime(row.at, lang)}</div>
        <div>{t("demandPage.chart.tip_demand", { pct: row.pct === null ? "—" : ltr(`${Math.round(row.pct)}/100`), tier: tierWord(t, row.tier) })}</div>
        <div>{t("demandPage.chart.avg")}: <b className="gp-num">{hourMoney(row.avg, lang)}</b></div>
        <div>{t("demandPage.chart.top25")}: <b className="gp-num">{hourMoney(row.top25, lang)}</b></div>
      </div>
    );
  };

  let body;
  if (q.isPending) body = <Skeleton height={260} radius="md" />;
  else if (q.error && !missing) body = <Alert color="bad" variant="light" role="alert">{errorMessage(t, q.error)}</Alert>;
  else if (!points.length) body = <p className="dm-empty">{t("demandPage.chart.empty")}</p>;
  else {
    const data = rows.map((r, i) => ({ ...r, i }));
    // A reading alone between two gaps has no line to belong to: it gets a dot.
    const loneDot = (key: "avg" | "top25", color: string) => ({ cx, cy, index }: DotItemDotProps) => (
      typeof cx === "number" && typeof cy === "number" && rows[index]?.[key] !== null
        && (rows[index - 1]?.[key] ?? null) === null && (rows[index + 1]?.[key] ?? null) === null
        ? <circle key={index} cx={cx} cy={cy} r={2.5} fill={color} /> : <g key={index} />
    );
    body = (
      <>
        <ul className="gp-legend dm-legend">
          {(["high", "mid", "low"] as const).map((k) => (
            <li key={k}><span className="gp-swatch" data-tier={k} style={k === "low" ? undefined : { background: TIER_COLOR[k] }} aria-hidden />{t(`demandPage.chart.${k}`)}</li>
          ))}
          <li><span className="dm-line" style={{ borderColor: AVG }} aria-hidden />{t("demandPage.chart.avg")}</li>
          <li><span className="dm-line dm-line-dash" style={{ borderColor: TOP }} aria-hidden />{t("demandPage.chart.top25")}</li>
        </ul>
        <svg width="0" height="0" className="dm-defs" aria-hidden focusable="false">
          <defs>
            <pattern id={LOW_PATTERN} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
              <rect width="6" height="6" fill={TIER_COLOR.low} />
              <line x1="0" y1="0" x2="0" y2="6" stroke="var(--gp-surface)" strokeWidth="2" />
            </pattern>
          </defs>
        </svg>
        <div className="dm-chart" dir="ltr" role="img" aria-label={`${t("demandPage.chart.aria", { name, count: points.length })}${latestText}`}>
          {/* A starting size, so the bars draw before the first measure (and in tests). */}
          <ResponsiveContainer width="100%" height="100%" initialDimension={{ width: 720, height: 260 }}>
            <ComposedChart data={data} margin={{ top: 8, right: 4, bottom: 0, left: 0 }} barCategoryGap={1}>
              <CartesianGrid vertical={false} stroke="var(--gp-grid)" />
              <XAxis dataKey="i" tick={AXIS_TICK} tickLine={false} axisLine={false} minTickGap={28}
                tickFormatter={(i: number) => (data[i]?.at ? axisTime(data[i].at!, range, lang) : "")} />
              <YAxis yAxisId="pct" domain={[0, 100]} ticks={[0, 50, 100]} tick={AXIS_TICK} tickLine={false} axisLine={false} width={34} />
              <YAxis yAxisId="usd" orientation="right" tick={AXIS_TICK} tickLine={false} axisLine={false} width={52}
                tickFormatter={(v: number) => formatMoney(String(v), lang, v >= 1 ? 2 : 3)} />
              <Tooltip content={renderTooltip} isAnimationActive={false} cursor={{ fill: "var(--gp-raise)" }} />
              <Bar yAxisId="pct" dataKey="pct" maxBarSize={22} name={t("demandPage.chart.demand")} isAnimationActive={false}>
                {data.map((r) => <Cell key={r.i} fill={r.tier === "low" ? `url(#${LOW_PATTERN})` : (r.tier && TIER_COLOR[r.tier]) || "var(--gp-muted)"} fillOpacity={0.85} />)}
              </Bar>
              {/* Gaps stay gaps: a missing reading breaks the lines. */}
              <Line yAxisId="usd" dataKey="avg" name={t("demandPage.chart.avg")} stroke={AVG} strokeWidth={2} dot={loneDot("avg", AVG)}
                connectNulls={false} isAnimationActive={false} />
              <Line yAxisId="usd" dataKey="top25" name={t("demandPage.chart.top25")} stroke={TOP} strokeWidth={1.5} strokeDasharray="5 4"
                dot={loneDot("top25", TOP)} connectNulls={false} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      </>
    );
  }

  return (
    <Panel eyebrow={t("demandPage.chart.eyebrow")} title={t("demandPage.chart.title")} className="dm-chart-panel"
      actions={
        <RangePicker<DemandRange> label={t("demandPage.chart.range")} value={range} onChange={setRange}
          options={RANGES.map((r) => ({ value: r, label: t(`demandPage.chart.r${r}`) }))} />
      }>
      {body}
      {points.length > 0 && historyShort(points, range) && (
        <p className="gp-hint dm-note">{t("demandPage.chart.short")}</p>
      )}
    </Panel>
  );
}
