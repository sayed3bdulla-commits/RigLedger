import { Skeleton, useDirection } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useRef, useState, type KeyboardEvent } from "react";
import { useTranslation } from "react-i18next";

import type { ConsistencyDay, EarningsData } from "../../api/earnings";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatDay, formatMoney, isLoss, locale } from "../../lib/format";

/** Ten days to a row (three rows); five on a phone, so each cell keeps room for its amount. */
const COLUMNS = 10;
const PHONE_COLUMNS = 5;
const LEVELS = 4;

export type CellKind = "gain" | "loss" | "zero" | "none";

/** How a day reads in the grid: no row (dashed), nothing either way, a gain or a loss, with a level
 *  1–4 against the period's largest gain (or loss), so a brighter cell earned more. */
export function cellOf(net: string | null, maxGain: number, maxLoss: number): { kind: CellKind; level: number } {
  if (net === null) return { kind: "none", level: 0 };
  const v = Number(net);
  if (Math.abs(v) < 0.005) return { kind: "zero", level: 0 };
  const top = v > 0 ? maxGain : maxLoss;
  return { kind: v > 0 ? "gain" : "loss", level: Math.min(LEVELS, Math.max(1, Math.ceil((Math.abs(v) / top) * LEVELS))) };
}

/** A day's net for the grid: none when the server says the day is empty, whatever it sends. */
const netOf = (d: ConsistencyDay) => (d.state === "empty" ? null : d.net);

/** The label on top of a cell: day and short month in the order of the panel's locale ("19 Nov" in
 *  en-GB, "Nov 19" in en-US, «19 نوف» in Arabic), with the page's own short month names (Intl has no
 *  short Arabic months). */
export function cellDate(day: string, months: string[], lang: Language, loc = locale(lang)): string {
  const d = Number(day.slice(8, 10));
  const m = months[Number(day.slice(5, 7)) - 1] ?? "";
  const parts = new Intl.DateTimeFormat(loc, { day: "numeric", month: "short", timeZone: "UTC" })
    .formatToParts(new Date(`${day.slice(0, 10)}T00:00:00Z`)).map((p) => p.type);
  return parts.indexOf("day") < parts.indexOf("month") ? `${d} ${m}` : `${m} ${d}`;
}

/** «انتظام الأرباح · 30 يوم»: the best day, the average recorded day and the days with a profit,
 *  then the 30 days as wide cells (oldest first, ten to a row), each with its date on top and what
 *  it earned after electricity under it; a day with no row is dashed with «—», a loss is red, today
 *  is outlined. Each day is a button named by its date and net that opens the day's detail; the
 *  arrow keys move between days. For the page's machines. */
export function Consistency({ data, onDay }: {
  data: EarningsData["consistency"] | undefined; onDay: (day: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { dir } = useDirection();
  const columns = useMediaQuery("(max-width: 37.5em)") ? PHONE_COLUMNS : COLUMNS;
  const months = t("earningsPage.cons.months", { returnObjects: true }) as unknown as string[];
  const days = data?.days ?? [];
  const [at, setAt] = useState<number | null>(null);
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const focusAt = at !== null && at < days.length ? at : days.length - 1; // today takes the tab stop
  const nets = days.map((d) => Number(netOf(d) ?? 0));
  const maxGain = Math.max(0, ...nets);
  const maxLoss = Math.max(0, ...nets.map((v) => -v));
  const money = (v: string) => formatMoney(v, lang);

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const forward = dir === "rtl" ? "ArrowLeft" : "ArrowRight";
    const back = dir === "rtl" ? "ArrowRight" : "ArrowLeft";
    const next = event.key === forward ? index + 1 : event.key === back ? index - 1
      : event.key === "ArrowDown" ? index + columns : event.key === "ArrowUp" ? index - columns
      : event.key === "Home" ? 0 : event.key === "End" ? days.length - 1 : null;
    if (next === null) return;
    event.preventDefault();
    if (next < 0 || next >= days.length) return;
    setAt(next);
    refs.current[next]?.focus();
  };

  return (
    <Panel eyebrow={t("earningsPage.cons.eyebrow")} title={t("earningsPage.cons.title")} className="earn-cons"
      actions={data && (
        <dl className="earn-cons-facts">
          <div>
            <dt>{t("earningsPage.cons.best")}</dt>
            <dd>
              <b className="gp-num" data-negative={isLoss(data.best?.net) || undefined}>{data.best ? money(data.best.net) : "—"}</b>
              {data.best && <small>{formatDay(data.best.day, lang)}</small>}
            </dd>
          </div>
          <div>
            <dt>{t("earningsPage.cons.average")}</dt>
            <dd><b className="gp-num" data-negative={isLoss(data.average) || undefined}>{data.average === null ? "—" : money(data.average)}</b></dd>
          </div>
          <div>
            <dt>{t("earningsPage.cons.earning")}</dt>
            <dd><b className="gp-num" dir="ltr">{data.earning_days} / {data.recorded_days}</b></dd>
          </div>
        </dl>
      )}>
      {!data ? <Skeleton height={190} radius="md" /> : (
        <>
          <div className="earn-cons-grid" role="group" aria-label={t("earningsPage.cons.grid")}>
            {days.map((d, i) => {
              const net = netOf(d);
              const cell = cellOf(net, maxGain, maxLoss);
              const date = formatDay(d.day, lang);
              const label = net === null ? t("earningsPage.cons.cell_none", { date }) : t("earningsPage.cons.cell", { date, amount: money(net) });
              const today = d.state === "today";
              return (
                <button key={d.day} ref={(el) => { refs.current[i] = el; }} type="button" className="earn-cell"
                  data-kind={cell.kind} data-level={cell.level || undefined} data-best={data.best?.day === d.day || undefined}
                  data-today={today || undefined} aria-current={today ? "date" : undefined}
                  aria-label={today ? `${label} · ${t("earningsPage.cons.today")}` : label} title={label}
                  aria-disabled={net === null || undefined} tabIndex={i === focusAt ? 0 : -1}
                  onFocus={() => setAt(i)} onKeyDown={(e) => onKeyDown(e, i)}
                  onClick={() => { if (net !== null) onDay(d.day); }}>
                  <span className="earn-cell-date" aria-hidden>{cellDate(d.day, months, lang)}</span>
                  <span className="earn-cell-amount gp-num" aria-hidden>{net === null ? "—" : money(net)}</span>
                </button>
              );
            })}
          </div>
          <div className="earn-cons-key" aria-hidden>
            <span>{t("earningsPage.cons.less")}</span>
            {Array.from({ length: LEVELS }, (_, i) => <i key={i} className="earn-swatch" data-kind="gain" data-level={i + 1} />)}
            <span>{t("earningsPage.cons.more")}</span>
            <i className="earn-swatch" data-kind="loss" /><span>{t("earningsPage.cons.loss")}</span>
            <i className="earn-swatch" data-kind="none" /><span>{t("earningsPage.cons.none")}</span>
            <i className="earn-swatch" data-today /><span>{t("earningsPage.cons.today")}</span>
          </div>
        </>
      )}
    </Panel>
  );
}
