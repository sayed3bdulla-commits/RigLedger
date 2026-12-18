import { Text } from "@mantine/core";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import type { Language } from "../i18n";
import { formatDateTime } from "../lib/format";

const TICK_MS = 15_000;

/** The time now, moving on every few seconds, for figures that count down. */
export function useNow(): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), TICK_MS);
    return () => clearInterval(id);
  }, []);
  return now;
}

/** What's left of a contract, in days, hours and minutes. */
export function TimeLeft({ end, now }: { end: string; now: number }) {
  const { t } = useTranslation();
  // Rounded up: the last minute still reads one minute, not nothing.
  const left = Math.max(0, Math.ceil((new Date(end).getTime() - now) / 60_000));
  if (left === 0) return <Text fw={600}>{t("rentals.ended_now")}</Text>;
  const days = Math.floor(left / 1440);
  const hours = Math.floor((left % 1440) / 60);
  const minutes = left % 60;
  const units = [["days", days], ["hours", hours], ["minutes", minutes]] as const;
  return (
    <div role="timer" aria-label={t("rentals.countdown_label", { days, hours, minutes })}>
      <Text size="sm" fw={600}>{t("rentals.left")}</Text>
      <div className="countdown" aria-hidden>
        {units.map(([unit, value]) => (
          <div className="countdown-unit" key={unit}>
            <span className="countdown-value">{String(value).padStart(2, "0")}</span>
            <span className="countdown-label">{t(`rentals.u_${unit}`)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

/** The contract from start to end, with how much of it has gone. */
export function ContractTimeline({ start, end, now }: { start: string; end: string; now: number }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const startMs = new Date(start).getTime();
  const endMs = new Date(end).getTime();
  const gone = endMs > startMs ? Math.min(100, Math.max(0, ((now - startMs) / (endMs - startMs)) * 100)) : 0;
  return (
    <div className="rental-card-timeline">
      <div className="thin-meter" role="progressbar" aria-valuenow={Math.round(gone)} aria-valuemin={0} aria-valuemax={100} aria-label={t("rentals.gone", { percent: Math.round(gone) })}>
        <span style={{ inlineSize: `${gone}%` }} />
      </div>
      <div className="timeline-ends">
        <span>{t("rentals.started_at", { at: formatDateTime(start, lang) })}</span>
        <span>{t("rentals.gone", { percent: Math.round(gone) })}</span>
        <span>{t("rentals.ends_at", { at: formatDateTime(end, lang) })}</span>
      </div>
    </div>
  );
}
