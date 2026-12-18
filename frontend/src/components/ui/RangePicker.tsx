import { useDirection } from "@mantine/core";
import { useRef, type KeyboardEvent, type ReactNode } from "react";

export interface RangeOption<T extends string> {
  value: T;
  label: ReactNode;
  disabled?: boolean;
}

/** One choice out of a few (a period: 24 ساعة · 7 أيام · 30 يوم …) as a segmented row. It is a radio
 *  group: Tab enters at the chosen option, the arrow keys move and choose (left and right follow the
 *  reading direction, so in Arabic the left arrow goes to the next option), Home and End jump to the
 *  ends. `label` names the group for screen readers («الفترة لكل الرسوم»). */
export function RangePicker<T extends string>({ value, onChange, options, label, className }: {
  value: T;
  onChange: (value: T) => void;
  options: RangeOption<T>[];
  label: string;
  className?: string;
}) {
  const { dir } = useDirection();
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const usable = options.map((o, i) => (o.disabled ? -1 : i)).filter((i) => i >= 0);
  const current = options.findIndex((o) => o.value === value);
  // With no valid choice the first usable option takes the tab stop, so the group stays reachable.
  const tabStop = current >= 0 && !options[current].disabled ? current : usable[0];

  const choose = (index: number) => {
    const option = options[index];
    if (!option || option.disabled) return;
    refs.current[index]?.focus();
    if (option.value !== value) onChange(option.value);
  };
  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const at = usable.indexOf(index);
    const forward = dir === "rtl" ? "ArrowLeft" : "ArrowRight";
    const back = dir === "rtl" ? "ArrowRight" : "ArrowLeft";
    let next: number | undefined;
    if (event.key === forward || event.key === "ArrowDown") next = usable[(at + 1) % usable.length];
    else if (event.key === back || event.key === "ArrowUp") next = usable[(at - 1 + usable.length) % usable.length];
    else if (event.key === "Home") next = usable[0];
    else if (event.key === "End") next = usable[usable.length - 1];
    if (next === undefined) return;
    event.preventDefault();
    choose(next);
  };

  return (
    <div role="radiogroup" aria-label={label} className={className ? `gp-range ${className}` : "gp-range"}>
      {options.map((option, index) => {
        const checked = index === current;
        return (
          <button key={option.value} ref={(el) => { refs.current[index] = el; }} type="button" role="radio"
            className="gp-range-opt" aria-checked={checked} disabled={option.disabled}
            tabIndex={index === tabStop ? 0 : -1}
            onClick={() => choose(index)} onKeyDown={(e) => onKeyDown(e, index)}>
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
