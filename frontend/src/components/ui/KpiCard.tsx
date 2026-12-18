import { Skeleton } from "@mantine/core";
import { useId, type ReactNode } from "react";

import { EstimateTag, type EstimateSource } from "../EstimateTag";

/** The colour of the card's thin top edge. */
export type KpiAccent = "blue" | "green" | "violet" | "amber" | "red" | "none";

/** One figure in a strip: a small label, the number large, one short line under it. A thin coloured
 *  edge on top says which family it belongs to; `hero` is the larger card of the page's first row.
 *  An estimate (`estimate`) carries the project's mark: the word «تقديري» beside the label (saying
 *  where it came from when the source is given) and a hatched edge. While `loading`, skeletons hold
 *  the place. The card is a group named by its label, so a test or a screen reader finds it by name.
 *  The value is a number: isolated left-to-right with tabular digits unless `valueDir` says "auto". */
export function KpiCard({
  label, value, sub, accent = "none", hero = false, loading = false, estimate = false, negative = false,
  icon, valueDir = "ltr", children,
}: {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  accent?: KpiAccent;
  hero?: boolean;
  loading?: boolean;
  estimate?: boolean | EstimateSource | null;
  /** A loss: the value takes the bad colour (the minus sign stays in the text). */
  negative?: boolean;
  icon?: ReactNode;
  valueDir?: "ltr" | "auto";
  /** Anything under the sub line, e.g. a progress bar. */
  children?: ReactNode;
}) {
  const labelId = useId();
  const shown = value === null || value === undefined || value === "" ? "—" : value;
  return (
    <div className="gp-kpi" role="group" aria-labelledby={labelId} aria-busy={loading || undefined}
      data-accent={accent} data-hero={hero || undefined} data-estimate={estimate ? "" : undefined}
      data-negative={(negative && !loading) || undefined}>
      <div className="gp-kpi-head">
        <div className="gp-kpi-label">
          <span id={labelId}>{label}</span>
          {estimate && <EstimateTag source={typeof estimate === "object" ? estimate : null} />}
        </div>
        {icon && <span className="gp-kpi-icon" aria-hidden>{icon}</span>}
      </div>
      {loading ? (
        <>
          <Skeleton height={hero ? 34 : 26} width="62%" radius="sm" my={2} />
          {sub !== undefined && <Skeleton height={10} width="42%" radius="sm" mt={4} />}
        </>
      ) : (
        <>
          <div className={valueDir === "ltr" ? "gp-kpi-value gp-num" : "gp-kpi-value"} dir={valueDir}>{shown}</div>
          {sub && <div className="gp-kpi-sub">{sub}</div>}
          {children && <div className="gp-kpi-body">{children}</div>}
        </>
      )}
    </div>
  );
}
