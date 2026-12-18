import { Skeleton } from "@mantine/core";
import { useReducedMotion } from "@mantine/hooks";
import { useTranslation } from "react-i18next";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, type TooltipContentProps } from "recharts";

import type { OverviewData } from "../../api/overview";
import { sumDecimals } from "../../api/partners";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatDateTime, formatMoney, isLoss, locale } from "../../lib/format";

// Three lines on one axis, all dollars (the owner, 2026-12-18: lines, as charts usually are): income,
// electricity, and the net drawn heaviest since it is the one read.
const INCOME = "var(--gp-good)";
const POWER = "var(--gp-edge-amber)";
const NET = "var(--gp-accent)";
const axisTick = { fontSize: 11, fill: "var(--gp-muted)" };

interface Row { day: string; label: string; revenue: number; electricity: number; net: number; raw: OverviewData["pulse"]["days"][number] }

/** «نبض الأرباح · آخر 7 أيام»: each day's income, electricity and net, with the week's totals in
 *  words under it (so the figures never rest on the colours) and the money held now on the end. */
export function Pulse({ data, loading }: { data?: OverviewData; loading: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const reduceMotion = useReducedMotion();
  const money = (v: string) => formatMoney(v, lang);
  const days = data?.pulse.days ?? [];
  const balance = data?.pulse.balance;
  const dayLong = new Intl.DateTimeFormat(locale(lang), { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  const date = (day: string) => dayLong.format(new Date(`${day}T00:00:00Z`));
  const rows: Row[] = days.map((d) => ({
    day: d.day, label: `${Number(d.day.slice(8, 10))}/${Number(d.day.slice(5, 7))}`,
    revenue: Number(d.revenue), electricity: Number(d.electricity), net: Number(d.net), raw: d,
  }));
  const total = (pick: (d: Row["raw"]) => string) => sumDecimals(days.map(pick));
  const legend = [
    { key: "revenue", label: t("overviewPage.pulse.revenue"), color: INCOME, line: true },
    { key: "electricity", label: t("overviewPage.pulse.electricity"), color: POWER, line: true },
    { key: "net", label: t("overviewPage.pulse.net"), color: NET, line: true },
  ];

  const renderTooltip = ({ active, payload }: TooltipContentProps) => {
    const row = active ? (payload?.[0]?.payload as Row | undefined) : undefined;
    if (!row) return null;
    return (
      <div className="ov-tip">
        <div className="ov-tip-head">{date(row.day)}</div>
        <ul>
          {legend.map((s) => (
            <li key={s.key}>
              <span className="ov-tip-key" data-line={s.line || undefined} style={{ background: s.color }} aria-hidden />
              <span>{s.label}</span>
              <b className="gp-num" data-negative={(s.key === "net" && isLoss(row.raw.net)) || undefined}>
                {money(row.raw[s.key as "revenue" | "electricity" | "net"])}
              </b>
            </li>
          ))}
        </ul>
      </div>
    );
  };

  const held = balance?.usd != null ? (
    <span className="ov-balance" title={balance.parts.filter((p) => p.usd != null).map((p) => `${p.platform === "clore" ? "Clore" : "Salad"} ${money(p.usd!)}${p.read_at ? ` · ${formatDateTime(p.read_at, lang)}` : ""}`).join("\n") || undefined}>
      <span className="gp-hint">{t("overviewPage.pulse.balance")}</span>
      <b className="gp-num" dir="ltr">{money(balance.usd)}</b>
    </span>
  ) : null;

  return (
    <Panel className="ov-pulse" eyebrow={t("overviewPage.pulse.eyebrow")} title={t("overviewPage.pulse.title")} actions={held}>
      {loading ? <Skeleton height={190} radius="md" /> : days.length === 0 ? <p className="gp-hint ov-empty">{t(data ? "overviewPage.pulse.empty" : "overviewPage.failed")}</p> : (
        <>
          <ul className="gp-legend">
            {legend.map((s) => (
              <li key={s.key}><span className="gp-swatch" data-line={s.line || undefined} style={{ background: s.color }} aria-hidden />{s.label}</li>
            ))}
          </ul>
          <div className="ov-pulse-chart" dir="ltr">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
                <CartesianGrid vertical={false} stroke="var(--gp-grid)" />
                <XAxis dataKey="label" tick={axisTick} tickLine={false} axisLine={false} padding={{ left: 10, right: 10 }} />
                <YAxis tick={axisTick} tickLine={false} axisLine={false} width={52}
                  tickFormatter={(v: number) => formatMoney(String(v), lang, Number.isInteger(v) ? 0 : 2)} />
                <ReferenceLine y={0} stroke="var(--gp-muted)" />
                <Tooltip content={renderTooltip} cursor={{ stroke: "var(--gp-muted)", strokeDasharray: "3 3" }} isAnimationActive={false} />
                <Line dataKey="revenue" name={legend[0].label} type="monotone" stroke={INCOME} strokeWidth={2}
                  dot={{ r: 3, strokeWidth: 0, fill: INCOME }} activeDot={{ r: 5 }} isAnimationActive={!reduceMotion} />
                <Line dataKey="electricity" name={legend[1].label} type="monotone" stroke={POWER} strokeWidth={2}
                  dot={{ r: 3, strokeWidth: 0, fill: POWER }} activeDot={{ r: 5 }} isAnimationActive={!reduceMotion} />
                <Line dataKey="net" name={legend[2].label} type="monotone" stroke={NET} strokeWidth={2.75}
                  dot={{ r: 4, strokeWidth: 2, stroke: "var(--gp-surface)", fill: NET }} activeDot={{ r: 6 }} isAnimationActive={!reduceMotion} />
              </LineChart>
            </ResponsiveContainer>
          </div>
          <dl className="ov-pulse-totals" aria-label={t("overviewPage.pulse.totals")}>
            <div><dt>{t("overviewPage.pulse.revenue")}</dt><dd className="gp-num" dir="ltr">{money(total((d) => d.revenue))}</dd></div>
            <div><dt>{t("overviewPage.pulse.electricity")}</dt><dd className="gp-num" dir="ltr">{money(total((d) => d.electricity))}</dd></div>
            <div><dt>{t("overviewPage.pulse.net")}</dt>
              <dd className={`gp-num${isLoss(total((d) => d.net)) ? " ov-loss" : ""}`} dir="ltr">{money(total((d) => d.net))}</dd></div>
          </dl>
        </>
      )}
    </Panel>
  );
}
