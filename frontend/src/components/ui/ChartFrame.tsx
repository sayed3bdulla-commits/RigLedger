import { UnstyledButton } from "@mantine/core";
import { IconChartBar } from "@tabler/icons-react";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

export interface LegendItem { key: string; label: ReactNode; color: string }

/** A chart in a panel. The owner's way (2026-12-13): the period's totals first (`summary`), and
 *  one quiet button that opens the day-by-day bars (the child) in place, and closes them again.
 *  No table view: the bars and the totals say it all. A chart with no `summary` shows its bars. */
export function ChartFrame({ title, legend, summary, actions, children }: {
  title: ReactNode; legend: LegendItem[]; summary?: ReactNode; actions?: ReactNode; children: ReactNode;
}) {
  const { t } = useTranslation();
  const [days, setDays] = useState(false);
  const titleId = useId();
  const showDays = days || summary === undefined;
  return (
    <section className="gp-panel" aria-labelledby={titleId}>
      <div className="gp-panel-head">
        <h2 className="gp-panel-title" id={titleId}>{title}</h2>
        <div className="gp-panel-actions">
          {actions}
          {summary !== undefined && (
            <UnstyledButton className="gp-toggle gp-toggle-quiet" aria-pressed={days} onClick={() => setDays((v) => !v)}>
              <IconChartBar size={15} stroke={1.8} aria-hidden />
              {t("chart.by_day")}
            </UnstyledButton>
          )}
        </div>
      </div>
      {showDays && legend.length > 1 && (
        <ul className="gp-legend">
          {legend.map((item) => (
            <li key={item.key}><span className="gp-swatch" style={{ background: item.color }} aria-hidden />{item.label}</li>
          ))}
        </ul>
      )}
      {showDays ? children : summary}
    </section>
  );
}
