import { useTranslation } from "react-i18next";

/** What a machine is doing now (spec.md "New API contracts": `State`). */
export type MachineState = "rented" | "mining" | "salad" | "idle" | "stopped";
/** Where a machine's money comes from (spec.md: `Source`). */
export type MachineSource = "clore" | "mining" | "salad" | "none";

/** A machine's state as a coloured dot and its word («مؤجّر», «يعدّن», «على Salad», «خامل»,
 *  «متوقف»), so it never rests on colour alone. `label={false}` keeps only the dot, for a place that
 *  already says the state in words; the dot then carries the word as its accessible name. */
export function StatusDot({ state, label = true }: { state: MachineState; label?: boolean }) {
  const { t } = useTranslation();
  const word = t(`ui.state.${state}`);
  if (!label) return <span className="gp-dot" data-state={state} role="img" aria-label={word} title={word} />;
  return (
    <span className="gp-status" data-state={state}>
      <span className="gp-dot" data-state={state} aria-hidden />
      {word}
    </span>
  );
}

/** The source of a machine's money as a small tag: «Clore», «تعدين XMR» (the coin when known),
 *  «Salad», or «—» for none. */
export function SourceTag({ source, coin }: { source: MachineSource; coin?: string | null }) {
  const { t } = useTranslation();
  const text = source === "mining" && coin ? t("ui.source.mining_coin", { coin: coin.toUpperCase() }) : t(`ui.source.${source}`);
  return <span className="gp-source" data-source={source}>{text}</span>;
}
