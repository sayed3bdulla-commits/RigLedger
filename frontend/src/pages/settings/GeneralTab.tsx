import { Button, Select, Table, Text, TextInput } from "@mantine/core";
import { IconKey } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { opsApi } from "../../api/operations";
import { projectApi } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { ChangeActionPassword } from "../../components/ActionPasswordGate";
import { FormModal, optional, useSave } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import { Editable } from "../../edits/EditSession";
import type { Language } from "../../i18n";
import { formatDateTime, localNow, trimDecimal } from "../../lib/format";
import { currencyCode } from "../../lib/panel";
import { InvoiceImages } from "./InvoiceImages";
import { UndoLast } from "./UndoLast";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;

// Editable keys and their allowed values (the backend validates again). "BHD" is the stored code of
// the install's local currency: it shows as that currency's own code.
const CHOICES: Record<string, string[] | null> = {
  timezone: null, accounting_day_start_hour: null, display_currency: ["USD", "BHD"],
  rounding_policy: ["half_up", "half_even", "down"], display_decimals: null,
  sync_interval_minutes: null, loss_policy: ["allocate", "carry_forward"], raw_snapshot_retention_days: null,
};
const NUMERIC = new Set(["accounting_day_start_hour", "display_decimals", "sync_interval_minutes", "raw_snapshot_retention_days"]);
const PREFIX: Record<string, string> = { loss_policy: "lp", rounding_policy: "rp" };

/** «عام» (admins): undo the last action, the invoice pictures, the action password (the owner's),
 *  the versioned settings and the exchange rates. */
export function GeneralTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const isOwner = useAuth().me?.user.is_owner ?? false;
  const settings = useQuery({ queryKey: ["settings", "current"], queryFn: opsApi.settings });
  const history = useQuery({ queryKey: ["settings", "history"], queryFn: opsApi.settingsHistory });
  const fx = useQuery({ queryKey: ["settings", "fx"], queryFn: projectApi.fxLatest });
  const [editing, setEditing] = useState<string | null>(null);
  const [fxOpen, setFxOpen] = useState(false);
  const [actionOpen, setActionOpen] = useState(false);
  const label = (key: string, value: unknown) =>
    PREFIX[key] ? t(`settings.${PREFIX[key]}_${String(value)}`) : key === "display_currency" ? currencyCode(String(value)) : String(value);

  return (
    <div className="settings-body">
      <UndoLast />

      <InvoiceImages />

      {isOwner && (
        <Panel title={t("settings.action_password")}
          actions={<Button size="xs" variant="default" leftSection={<IconKey size={15} aria-hidden />} onClick={() => setActionOpen(true)}>{t("action_password.change")}</Button>}>
          <Text size="sm" c="dimmed">{t("settings.action_password_hint")}</Text>
        </Panel>
      )}

      <Panel title={t("settings.general")} hint={t("settings.versioned_hint")}>
        <ErrorAlert error={settings.error} />
        <Table.ScrollContainer minWidth={560}><Table verticalSpacing="sm" aria-label={t("settings.general")}>
          <Table.Tbody>
            {Object.keys(CHOICES).map((key) => {
              const versions = history.data?.filter((v) => v.key === key) ?? [];
              return (
                <Table.Tr key={key}>
                  <Table.Td>{t(`settings.key_${key}`)}</Table.Td>
                  <Table.Td fw={600} dir="auto">{settings.data && (NUMERIC.has(key) ? (
                    <Editable id={`setting:${key}`} label={t(`settings.key_${key}`)} value={String(settings.data[key])} before={String(settings.data[key])}
                      check={(v) => /^\d{1,6}$/.test(v)} save={(v) => () => opsApi.setSetting(key, Number(v))}>
                      {label(key, settings.data[key])}
                    </Editable>
                  ) : label(key, settings.data[key]))}</Table.Td>
                  <Table.Td><Text size="xs" c="dimmed">{versions[0] && !versions[0].effective_from.startsWith("2000") ? `${t("common.since")} ${formatDateTime(versions[0].effective_from, lang)}` : ""}</Text></Table.Td>
                  <Table.Td><Button size="compact-xs" variant="subtle" onClick={() => setEditing(key)}>{t("settings.edit")}</Button></Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table></Table.ScrollContainer>
      </Panel>

      <Panel title={t("settings.fx")} actions={<Button size="xs" variant="default" onClick={() => setFxOpen(true)}>{t("settings.add_fx")}</Button>}>
        <Table.ScrollContainer minWidth={480}><Table verticalSpacing="xs" aria-label={t("settings.fx")}>
          <Table.Tbody>
            {fx.data?.map((r) => (
              <Table.Tr key={r.base}>
                <Table.Td style={num} dir="ltr" fw={600}>1 {currencyCode(r.base)} = ${trimDecimal(Number(r.rate) < 1 ? Number(r.rate).toPrecision(4) : Number(r.rate).toFixed(2))}</Table.Td>
                <Table.Td style={num}>{formatDateTime(r.as_of, lang)}</Table.Td>
                <Table.Td><Text size="sm" c="dimmed">{r.source === "coingecko" ? t("settings.fx_auto") : t("settings.fx_manual")}</Text></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table></Table.ScrollContainer>
      </Panel>

      <SettingForm key={editing ?? "none"} settingKey={editing} current={editing ? settings.data?.[editing] : undefined} onClose={() => setEditing(null)} />
      <FxForm opened={fxOpen} onClose={() => setFxOpen(false)} />
      <ChangeActionPassword opened={actionOpen} onClose={() => setActionOpen(false)} />
    </div>
  );
}

function SettingForm({ settingKey, current, onClose }: { settingKey: string | null; current: unknown; onClose: () => void }) {
  const { t } = useTranslation();
  const [value, setValue] = useState(current === undefined ? "" : String(current));
  const [reason, setReason] = useState("");
  const key = settingKey ?? "";
  const s = useSave(() => opsApi.setSetting(key, NUMERIC.has(key) ? Number(value) : value, optional(reason)), "settings", onClose);
  const choices = CHOICES[key];
  return (
    <FormModal title={settingKey ? t(`settings.key_${settingKey}`) : ""} opened={settingKey !== null} onClose={onClose}
      error={s.error} busy={s.busy} onSubmit={() => (value.trim() ? s.save() : s.setError(t("common.required")))}>
      {choices ? (
        <Select label={t("settings.value")} value={value} allowDeselect={false} onChange={(v) => setValue(v ?? value)}
          data={choices.map((c) => ({ value: c, label: PREFIX[key] ? t(`settings.${PREFIX[key]}_${c}`) : key === "display_currency" ? currencyCode(c) : c }))} />
      ) : (
        <TextInput label={t("settings.value")} value={value} onChange={(e) => setValue(e.currentTarget.value)} dir="ltr"
          inputMode={NUMERIC.has(key) ? "numeric" : undefined} />
      )}
      <TextInput label={t("common.reason")} value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={2000} />
    </FormModal>
  );
}

function FxForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [base, setBase] = useState("");
  const [rate, setRate] = useState("");
  const [asOf, setAsOf] = useState(localNow().slice(0, 16));
  const s = useSave(() => opsApi.addFxRate({ base, quote: "USD", rate, as_of: new Date(asOf).toISOString() }), "settings",
    () => { setRate(""); onClose(); });
  const bad = rate !== "" && !/^\d{1,20}(\.\d{1,18})?$/.test(rate);
  return (
    <FormModal title={t("settings.add_fx")} opened={opened} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (!base.trim() || !rate || bad ? s.setError(t("common.required")) : s.save())}>
      <TextInput label={t("settings.fx_base")} value={base} onChange={(e) => setBase(e.currentTarget.value.toUpperCase())} dir="ltr" placeholder="BTC" />
      <TextInput label={t("settings.fx_rate")} value={rate} onChange={(e) => setRate(e.currentTarget.value.trim())} dir="ltr" inputMode="decimal"
        error={bad ? t("common.invalid_amount") : undefined} />
      <TextInput type="datetime-local" label={t("settings.fx_as_of")} value={asOf} onChange={(e) => setAsOf(e.currentTarget.value)} dir="ltr" />
    </FormModal>
  );
}
