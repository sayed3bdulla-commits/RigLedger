import { Button, Select, Table, Text, TextInput, VisuallyHidden } from "@mantine/core";
import { IconKey } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { opsApi } from "../../api/operations";
import { useAuth } from "../../auth/AuthProvider";
import { ChangeActionPassword } from "../../components/ActionPasswordGate";
import { FormModal, optional, useSave } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import { Editable } from "../../edits/EditSession";
import type { Language } from "../../i18n";
import { formatDateTime } from "../../lib/format";
import { InvoiceImages } from "./InvoiceImages";
import { LocalCurrencyCard } from "./LocalCurrencyCard";
import { UndoLast } from "./UndoLast";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

// The settings that really drive something, and their allowed values (the backend validates again).
// Display currency, display decimals, rounding policy and the sync interval are no longer offered: nothing
// on the panel read them (the local currency card owns the currency and its places, cents round half up
// everywhere, and the data collection runs on its own timer, shown in Quick settings). The exchange rate
// lives in the local currency card only.
const CHOICES: Record<string, string[] | null> = {
  timezone: null, accounting_day_start_hour: null, loss_policy: ["allocate", "carry_forward"], raw_snapshot_retention_days: null,
};
const NUMERIC = new Set(["accounting_day_start_hour", "raw_snapshot_retention_days"]);
const PREFIX: Record<string, string> = { loss_policy: "lp" };

type Choice = { value: string; label: string };
let zones: Choice[] | null = null;

/** Every time zone the browser knows, with its offset from UTC now: "Asia/Bahrain (UTC+03:00)". Worked out
 *  once; a stored zone the list lacks is added as it is. */
function zoneChoices(current: string): Choice[] {
  zones ??= allZones();
  return !current || zones.some((z) => z.value === current) ? zones : [{ value: current, label: current }, ...zones];
}

function allZones(): Choice[] {
  const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  const names = new Set(intl.supportedValuesOf?.("timeZone") ?? []);
  names.add("UTC");
  const now = new Date();
  return [...names].sort().map((zone) => {
    let offset = "";
    try {
      offset = new Intl.DateTimeFormat("en-US", { timeZone: zone, timeZoneName: "longOffset" }).formatToParts(now)
        .find((part) => part.type === "timeZoneName")?.value.replace("GMT", "UTC") ?? "";
    } catch {
      /* a zone this browser can't format: shown without its offset */
    }
    return { value: zone, label: offset ? `${zone.replace(/_/g, " ")} (${offset === "UTC" ? "UTC+00:00" : offset})` : zone };
  });
}

/** «عام» (admins): undo the last action, the invoice pictures, the action password (the owner's),
 *  the local currency and the versioned settings. */
export function GeneralTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const isOwner = useAuth().me?.user.is_owner ?? false;
  const settings = useQuery({ queryKey: ["settings", "current"], queryFn: opsApi.settings });
  const history = useQuery({ queryKey: ["settings", "history"], queryFn: opsApi.settingsHistory });
  const [editing, setEditing] = useState<string | null>(null);
  const [actionOpen, setActionOpen] = useState(false);
  const label = (key: string, value: unknown) => (PREFIX[key] ? t(`settings.${PREFIX[key]}_${String(value)}`) : String(value));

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

      <LocalCurrencyCard />

      <Panel title={t("settings.general")} hint={t("settings.versioned_hint")}>
        <ErrorAlert error={settings.error} />
        <Table.ScrollContainer minWidth={560}><Table verticalSpacing="sm" aria-label={t("settings.general")}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>{t("settings.setting")}</Table.Th>
              <Table.Th>{t("settings.value")}</Table.Th>
              <Table.Th>{t("settings.in_force")}</Table.Th>
              <Table.Th><VisuallyHidden>{t("settings.edit")}</VisuallyHidden></Table.Th>
            </Table.Tr>
          </Table.Thead>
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
                  <Table.Td><Button size="compact-sm" variant="subtle" aria-label={t("settings.edit_of", { name: t(`settings.key_${key}`) })} onClick={() => setEditing(key)}>{t("settings.edit")}</Button></Table.Td>
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table></Table.ScrollContainer>
      </Panel>

      <SettingForm key={editing ?? "none"} settingKey={editing} current={editing ? settings.data?.[editing] : undefined} onClose={() => setEditing(null)} />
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
      {key === "timezone" ? (
        <Select label={t("settings.value")} value={value} allowDeselect={false} onChange={(v) => setValue(v ?? value)} searchable
          placeholder={t("settings.tz_search")} nothingFoundMessage={t("settings.tz_none")} limit={60}
          data={zoneChoices(value)} comboboxProps={{ withinPortal: true }} />
      ) : choices ? (
        <Select label={t("settings.value")} value={value} allowDeselect={false} onChange={(v) => setValue(v ?? value)}
          data={choices.map((c) => ({ value: c, label: PREFIX[key] ? t(`settings.${PREFIX[key]}_${c}`) : c }))} />
      ) : (
        <TextInput label={t("settings.value")} value={value} onChange={(e) => setValue(e.currentTarget.value)} dir="ltr"
          inputMode={NUMERIC.has(key) ? "numeric" : undefined} />
      )}
      <TextInput label={t("common.reason")} value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={2000} />
    </FormModal>
  );
}
