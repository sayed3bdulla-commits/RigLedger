import type { ReactNode } from "react";

export interface PeriodItem { key: string; label: ReactNode; color: string; value: string }

/** A period in one look (the owner, 2026-12-13: «مجموع 7 أيام وليس كل يوم بمفرده»): its total,
 *  then each part's total with a bar of its size and its share of what was earned. */
export function PeriodSummary({ total, totalLabel, sub, items, format }: {
  total: string; totalLabel: ReactNode; sub?: ReactNode; items: PeriodItem[]; format: (v: string) => string;
}) {
  const nums = items.map((i) => Number(i.value));
  const widest = Math.max(...nums.map(Math.abs), 0);
  const positive = nums.reduce((s, v) => s + (v > 0 ? v : 0), 0);
  return (
    <div className="gp-period">
      <div className="gp-period-total">
        <span>{totalLabel}</span>
        <b className="gp-num" dir="ltr" data-negative={Number(total) < 0 || undefined}>{format(total)}</b>
        {sub && <small>{sub}</small>}
      </div>
      {items.length > 1 && (
        <ul className="gp-period-list">
          {items.map((item, i) => {
            const v = nums[i];
            const width = widest > 0 ? Math.max((Math.abs(v) / widest) * 100, v !== 0 ? 2 : 0) : 0;
            const share = positive > 0 && v > 0 ? Math.round((v / positive) * 100) : null;
            return (
              <li key={item.key}>
                <span className="gp-period-name"><span className="gp-swatch" style={{ background: item.color }} aria-hidden />{item.label}</span>
                <span className="gp-period-bar" aria-hidden>
                  <i style={{ inlineSize: `${width}%`, background: v < 0 ? "var(--gp-bad)" : item.color }} />
                </span>
                <b className="gp-num" dir="ltr" data-negative={v < 0 || undefined}>{format(item.value)}</b>
                <small className="gp-num">{share !== null ? `${share}%` : ""}</small>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
