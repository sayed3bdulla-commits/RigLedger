import type { ReactNode } from "react";

/** One headline figure. "hero" sits on the brand gradient; the value is a number, so it is
 *  isolated left-to-right with tabular digits. A negative figure (a loss) takes the bad tone. */
export function FigureTile({ label, value, sub, tone = "plain", negative = false }: {
  label: ReactNode; value: ReactNode; sub?: ReactNode; tone?: "hero" | "plain"; negative?: boolean;
}) {
  return (
    <div className="gp-figure" data-tone={tone} data-negative={negative || undefined}>
      <div className="gp-figure-label">{label}</div>
      <div className="gp-figure-value gp-num" dir="ltr">{value}</div>
      {sub && <div className="gp-figure-sub">{sub}</div>}
    </div>
  );
}
