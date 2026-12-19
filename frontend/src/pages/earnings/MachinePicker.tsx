import { Button, Checkbox, CloseButton, Popover } from "@mantine/core";
import { IconChevronDown } from "@tabler/icons-react";
import { useTranslation } from "react-i18next";

/** A machine the picker offers: its series key, its name and its series colour (series.ts). */
export interface PickMachine { key: string; name: string; color: string }

/** The keys a choice stands for, in the list's order; picking every machine is the same as «all»
 *  (an empty list), so the address and the query stay short. Keys the side doesn't have are dropped. */
export function normalizePick(keys: string[], machines: { key: string }[]): string[] {
  const picked = machines.filter((m) => keys.includes(m.key)).map((m) => m.key);
  return picked.length === machines.length ? [] : picked;
}

/** The machines a page's figures are for, read from the address (`devices=a,b`). */
export const parsePick = (raw: string | null): string[] => (raw ? raw.split(",").map((k) => k.trim()).filter(Boolean) : []);

/** «الأجهزة»: the one choice at the top of the earnings page that every figure under it follows.
 *  «كل الأجهزة» by default; ticking a machine shows that machine only, ticking more adds them, and
 *  unticking the last one goes back to all. The picked machines also sit beside the button as chips
 *  that each take one out, with «عرض الكل» to start again. `value` is [] for all. */
export function MachinePicker({ machines, value, onChange }: {
  machines: PickMachine[];
  value: string[];
  onChange: (keys: string[]) => void;
}) {
  const { t } = useTranslation();
  const picked = machines.filter((m) => value.includes(m.key));
  const all = picked.length === 0;
  const name = t("earningsPage.scope.label");
  const toggle = (key: string, on: boolean) => {
    const next = new Set(picked.map((m) => m.key));
    if (on) next.add(key);
    else next.delete(key);
    onChange(normalizePick([...next], machines));
  };
  const label = all ? t("earningsPage.scope.all", { count: machines.length })
    : picked.length === 1 ? picked[0].name : t("earningsPage.scope.some", { n: picked.length, m: machines.length });
  const swatches = (all ? machines : picked).slice(0, 5);

  return (
    <div className="earn-scope" role="group" aria-label={name}>
      <span className="earn-scope-label" aria-hidden>{name}</span>
      <Popover position="bottom-start" shadow="md" trapFocus withinPortal>
        <Popover.Target>
          <Button variant="default" className="earn-scope-button" disabled={machines.length === 0}
            aria-label={`${name}: ${label}`} rightSection={<IconChevronDown size={15} aria-hidden />}
            leftSection={swatches.length > 0 && (
              <span className="gp-mfilter-swatches" aria-hidden>
                {swatches.map((m) => <span key={m.key} className="gp-swatch" style={{ background: m.color }} />)}
              </span>
            )}>
            {label}
          </Button>
        </Popover.Target>
        <Popover.Dropdown aria-label={name} p="xs" miw={240}>
          <ul className="gp-mfilter-list earn-pick-list" aria-label={name}>
            <li className="gp-mfilter-row earn-pick-all">
              <Checkbox size="xs" checked={all} onChange={() => onChange([])} label={t("earningsPage.scope.all_short")} />
            </li>
            {machines.map((m) => (
              <li key={m.key} className="gp-mfilter-row">
                <Checkbox size="xs" checked={value.includes(m.key)} onChange={(e) => toggle(m.key, e.currentTarget.checked)}
                  label={<span className="earn-pick-name"><span className="gp-swatch" style={{ background: m.color }} aria-hidden />{m.name}</span>} />
              </li>
            ))}
          </ul>
        </Popover.Dropdown>
      </Popover>
      {!all && (
        <>
          <ul className="earn-scope-chips" aria-label={t("earningsPage.scope.picked")}>
            {picked.map((m) => (
              <li key={m.key} className="earn-chip">
                <span className="gp-swatch" style={{ background: m.color }} aria-hidden />
                <span className="earn-chip-name">{m.name}</span>
                <CloseButton size="md" aria-label={t("earningsPage.scope.remove", { name: m.name })} onClick={() => toggle(m.key, false)} />
              </li>
            ))}
          </ul>
          <Button size="compact-sm" variant="subtle" onClick={() => onChange([])}>{t("earningsPage.scope.reset")}</Button>
        </>
      )}
    </div>
  );
}
