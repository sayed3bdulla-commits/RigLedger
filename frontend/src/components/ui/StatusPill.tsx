import type { ReactNode } from "react";

export type StatusTone = "good" | "bad" | "warn" | "idle";

/** A state as icon plus words, so it never rests on colour alone. */
export function StatusPill({ tone, icon, label }: { tone: StatusTone; icon: ReactNode; label: ReactNode }) {
  return (
    <span className="gp-pill" data-tone={tone}>
      <span className="gp-pill-icon" aria-hidden>{icon}</span>
      {label}
    </span>
  );
}
