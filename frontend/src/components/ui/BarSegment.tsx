import type { BarShapeProps } from "recharts";

const GAP = 2; // px of surface between stacked segments
const RADIUS = 4; // px, the rounded data end

/** One day of a stacked bar chart, with what its segments need to find the ends of the stack. */
export interface Row {
  day: string; label: string; total: string; values: Record<string, string>;
  /** Series position of the topmost positive and the lowest negative segment, or -1. */
  top: number; bottom: number;
  [slot: `s${number}`]: number;
}

/** One stacked segment: its outer end rounded when it is the end of the stack, otherwise pulled
 *  back by the surface gap. The end at zero stays square and on the baseline. */
export function Segment({ x, y, width, height, fill, position, payload }: BarShapeProps & { position: number }) {
  const row = payload as Row;
  const top = Math.min(y, y + height);
  let h = Math.abs(height);
  if (!(h > 0) || !(width > 0)) return <g />;
  const positive = (row[`s${position}`] ?? 0) > 0;
  const end = positive ? row.top === position : row.bottom === position;
  const r = end ? Math.min(RADIUS, h, width / 2) : 0;
  let y0 = top;
  if (!end) {
    h = Math.max(0, h - GAP);
    if (positive) y0 = top + GAP;
  }
  if (h === 0) return <g />;
  const x1 = x + width;
  const y1 = y0 + h;
  const d = positive
    ? `M${x},${y1} V${y0 + r} Q${x},${y0} ${x + r},${y0} H${x1 - r} Q${x1},${y0} ${x1},${y0 + r} V${y1} Z`
    : `M${x},${y0} V${y1 - r} Q${x},${y1} ${x + r},${y1} H${x1 - r} Q${x1},${y1} ${x1},${y1 - r} V${y0} Z`;
  return <path d={d} fill={fill} />;
}
