import { useEffect, useRef, useState, type FocusEvent, type KeyboardEvent, type ReactNode } from "react";

/** One slice: `value` sizes it, `display` is how its value reads in the centre and the list. */
export interface RingSlice { key: string; value: number; fill: string; label: string; display: string }

interface Props {
  slices: RingSlice[];
  size: number;
  thickness: number;
  /** What the centre says when nothing is pointed at. */
  centre: { value: ReactNode; label: ReactNode; testId?: string };
  active: string | null;
  onActive: (key: string | null) => void;
  label: string;
  /** Show each slice's share of the ring in the centre when it is pointed at (default true). */
  shares?: boolean;
}

const GAP = 0.6; // of the ring's 100 units, between slices

/** An interactive donut: pointing at a slice (mouse, touch or keyboard), or at its row in the
 *  list beside it, lifts that slice, dims the rest and puts its value and share in the centre. */
export function Ring({ slices, size, thickness, centre, active, onActive, label, shares = true }: Props) {
  const [drawn, setDrawn] = useState(false);
  useEffect(() => {
    const id = requestAnimationFrame(() => setDrawn(true));
    return () => cancelAnimationFrame(id);
  }, []);
  const shown = slices.filter((s) => s.value > 0);
  const total = shown.reduce((sum, s) => sum + s.value, 0);
  const r = size / 2 - thickness / 2 - 6; // room for the lifted slice
  const gap = shown.length > 1 ? GAP : 0;
  let start = 0;
  const arcs = shown.map((s) => {
    const len = total > 0 ? (s.value / total) * 100 : 0;
    const arc = { ...s, start, len: Math.max(len - gap, 0.4), share: len };
    start += len;
    return arc;
  });
  const on = arcs.find((a) => a.key === active);
  // One tab stop for the whole ring; the arrow keys (and Home/End) move between its slices.
  const refs = useRef<(SVGCircleElement | null)[]>([]);
  const activeIndex = arcs.findIndex((a) => a.key === active);
  const tabStop = activeIndex >= 0 ? activeIndex : 0;
  const move = (e: KeyboardEvent<SVGCircleElement>, index: number) => {
    const last = arcs.length - 1;
    const next = e.key === "ArrowRight" || e.key === "ArrowDown" ? (index + 1) % arcs.length
      : e.key === "ArrowLeft" || e.key === "ArrowUp" ? (index - 1 + arcs.length) % arcs.length
      : e.key === "Home" ? 0 : e.key === "End" ? last : -1;
    if (next < 0) return;
    e.preventDefault();
    refs.current[next]?.focus();
  };
  const pct = (v: number) => `${v >= 10 || v === 0 ? Math.round(v) : v.toFixed(1)}%`;

  return (
    <div className="gp-ring" style={{ inlineSize: size, blockSize: size }} data-active={on ? "" : undefined}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} role="group" aria-label={label}
        onMouseLeave={() => onActive(null)}>
        <g transform={`rotate(-90 ${size / 2} ${size / 2})`}>
          <circle className="gp-ring-track" cx={size / 2} cy={size / 2} r={r} strokeWidth={thickness} />
          {arcs.map((a, i) => (
            <circle key={a.key} ref={(el) => { refs.current[i] = el; }} className="gp-ring-slice" cx={size / 2} cy={size / 2} r={r} pathLength={100}
              stroke={a.fill} strokeWidth={a.key === active ? thickness + 8 : thickness}
              strokeDasharray={`${drawn ? a.len : 0} ${drawn ? 100 - a.len : 100}`} strokeDashoffset={-a.start}
              data-active={a.key === active || undefined} data-dim={(on && a.key !== active) || undefined}
              tabIndex={i === tabStop ? 0 : -1} role="img" onKeyDown={(e) => move(e, i)} aria-label={`${a.label}: ${a.display}${shares ? ` (${pct(a.share)})` : ""}`}
              onMouseEnter={() => onActive(a.key)} onFocus={() => onActive(a.key)} onBlur={() => onActive(null)}
              onClick={() => onActive(a.key === active ? null : a.key)} />
          ))}
        </g>
      </svg>
      <div className="gp-ring-centre" aria-live="polite">
        {on ? (
          <>
            <b className="gp-num" dir="ltr">{on.display}</b>
            <span>{on.label}</span>
            {shares && <small className="gp-num" dir="ltr">{pct(on.share)}</small>}
          </>
        ) : (
          <>
            <b className="gp-num" dir="ltr" data-testid={centre.testId}>{centre.value}</b>
            <span>{centre.label}</span>
          </>
        )}
      </div>
    </div>
  );
}

/** Props for a list row that points at its slice: hovering it lifts the slice. Not a tab stop of its
 *  own: the row already says its value, and the ring has its own (one) tab stop. */
export function ringRow(key: string, active: string | null, onActive: (key: string | null) => void) {
  return {
    "data-active": key === active || undefined,
    "data-dim": (active !== null && key !== active) || undefined,
    onMouseEnter: () => onActive(key),
    onMouseLeave: () => onActive(null),
    onFocus: () => onActive(key),
    onBlur: (e: FocusEvent) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) onActive(null); },
  };
}
