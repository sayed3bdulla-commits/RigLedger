import { useState, type ReactNode } from "react";

import { Ring, ringRow, type RingSlice } from "./Ring";

/** A slice and its row in the list: `sub` is a muted second line under it. */
export interface RingCardRow extends RingSlice { sub?: ReactNode }

/** A titled interactive donut with its list beside it: pointing at a slice or its row lifts it and
 *  puts its value and share in the centre (see Ring). Rows whose value is 0 stay in the list but get
 *  no slice. `children` go under the donut and list (facts, notes). */
export function RingCard({ title, rows, centre, size = 148, thickness = 16, shares = true, children }: {
  title: ReactNode; rows: RingCardRow[]; centre: { value: ReactNode; label: ReactNode; testId?: string };
  size?: number; thickness?: number; shares?: boolean; children?: ReactNode;
}) {
  const [active, setActive] = useState<string | null>(null);
  const label = typeof title === "string" ? title : undefined;
  return (
    <section className="gp-ringcard" aria-label={label}>
      <h3 className="gp-ringcard-title">{title}</h3>
      <div className="gp-ringcard-body">
        <Ring slices={rows} size={size} thickness={thickness} centre={centre} active={active} onActive={setActive}
          label={label ?? ""} shares={shares} />
        <ul className="gp-ringcard-list">
          {rows.map((r) => (
            <li key={r.key} {...(r.value > 0 ? ringRow(r.key, active, setActive) : {})}>
              <span className="gp-swatch" style={{ background: r.fill }} aria-hidden />
              <span className="gp-ringcard-name">{r.label}</span>
              <b className="gp-num" dir="ltr">{r.display}</b>
              {r.sub && <small>{r.sub}</small>}
            </li>
          ))}
        </ul>
      </div>
      {children}
    </section>
  );
}

/** Label and value rows under a card: the value at the far end, tabular digits. */
export function Facts({ rows }: { rows: { label: ReactNode; value: ReactNode; strong?: boolean }[] }) {
  return (
    <dl className="gp-facts">
      {rows.map((r, i) => (
        <div key={i} data-strong={r.strong || undefined}>
          <dt>{r.label}</dt>
          <dd>{r.value}</dd>
        </div>
      ))}
    </dl>
  );
}
