import { Button, Group, Loader, Modal, SegmentedControl, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { partnersApi, type FeeMode, type FeeRule, type FeeRules } from "../../api/partners";
import { useAuth } from "../../auth/AuthProvider";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatMoney, monthName, normalizeAmount } from "../../lib/format";
import { useSection } from "../../section";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

type Choice = FeeMode | "same";
const VALUE_RE = /^\d+(\.\d{1,4})?$/;

/** «$1.25 شهريًا», «5% من ربح الشهر» or «بدون». */
export function ruleText(t: (k: string, o?: Record<string, unknown>) => string, lang: Language, rule: FeeRule): string {
  if (rule.mode === "none") return t("fees.none");
  if (rule.mode === "percent") return t("fees.percent_text", { value: Number(rule.value) });
  return t("fees.fixed_text", { amount: formatMoney(rule.value, lang) });
}

/** The version of the rules in force now (the last one). */
const current = (r: FeeRules) => r.versions[r.versions.length - 1];

/** «الرسوم»: the platform and withdrawal fee taken off each partner's due (services/dues.py
 *  `fee_rules`), what is in force and from when, each partner's own fee, and for a manager the window
 *  to change it from any month on. Months not paid yet follow at once; paid ones keep their fee. */
export function FeesTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { section } = useSection();
  const manage = useAuth().can("manage_partners");
  const q = useQuery({ queryKey: ["dues", "fees", section], queryFn: () => partnersApi.feeRules(section) });
  const [open, setOpen] = useState(false);
  const data = q.data;
  const now = data ? current(data) : undefined;
  const name = (id: string) => data?.partners.find((p) => String(p.id) === id)?.name ?? id;
  const own = now ? Object.entries(now.partners) : [];

  return (
    <div className="settings-body">
      <Panel title={t("fees.title")} hint={now ? t("fees.from", { month: monthName(now.from, lang) }) : undefined}
        actions={manage && data && <Button size="xs" variant="light" onClick={() => setOpen(true)}>{t("fees.edit")}</Button>}>
        {q.isPending && <Loader size="sm" />}
        <ErrorAlert error={q.error} />
        {now && (
          <Stack gap="sm">
            <Text fw={700} size="lg">{ruleText(t, lang, now.default)}</Text>
            {own.length > 0 && (
              <Table verticalSpacing={6} aria-label={t("settings.fees_own")} maw={560}>
                <Table.Thead><Table.Tr><Table.Th>{t("fees.partner")}</Table.Th><Table.Th>{t("settings.fees_own")}</Table.Th></Table.Tr></Table.Thead>
                <Table.Tbody>
                  {own.map(([id, rule]) => (
                    <Table.Tr key={id}><Table.Td>{name(id)}</Table.Td><Table.Td>{ruleText(t, lang, rule)}</Table.Td></Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Stack>
        )}
      </Panel>
      {open && data && <FeeForm data={data} section={section} onClose={() => setOpen(false)} />}
    </div>
  );
}

function FeeForm({ data, section, onClose }: { data: FeeRules; section: "gpu" | "asic"; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const now = current(data);
  const [from, setFrom] = useState(data.running);
  const [mode, setMode] = useState<FeeMode>(now.default.mode);
  const [value, setValue] = useState(now.default.mode === "none" ? "" : now.default.value);
  const [own, setOwn] = useState<Record<number, { mode: Choice; value: string }>>({});
  useEffect(() => {
    setOwn(Object.fromEntries(data.partners.map((p) => {
      const r = now.partners[String(p.id)];
      return [p.id, r ? { mode: r.mode as Choice, value: r.mode === "none" ? "" : r.value } : { mode: "same" as Choice, value: "" }];
    })));
  }, [data, now]);
  const bad = (m: Choice, v: string) => (m === "fixed" || m === "percent") && (!VALUE_RE.test(v) || (m === "percent" && Number(v) > 100));
  const invalid = bad(mode, value) || Object.values(own).some((o) => bad(o.mode, o.value)) || !/^\d{4}-\d{2}$/.test(from);
  const save = useMutation({
    mutationFn: () => partnersApi.setFeeRules({
      kind: section, from_month: from,
      default: mode === "none" ? { mode } : { mode, value },
      partners: Object.fromEntries(Object.entries(own).filter(([, o]) => o.mode !== "same")
        .map(([id, o]) => [id, o.mode === "none" ? { mode: "none" as FeeMode } : { mode: o.mode as FeeMode, value: o.value }])),
    }),
    onSuccess: () => {
      void qc.invalidateQueries();
      notifications.show({ message: t("fees.saved") });
      onClose();
    },
  });
  const modes = [
    { value: "fixed", label: t("fees.mode_fixed") }, { value: "percent", label: t("fees.mode_percent") }, { value: "none", label: t("fees.mode_none") },
  ];
  return (
    <Modal opened onClose={onClose} title={t("fees.title")} size="lg" centered>
      <Stack gap="sm">
        <ErrorAlert error={save.error} />
        <Text size="sm" c="dimmed">{t("fees.hint")}</Text>
        <TextInput type="month" label={t("fees.from_label")} description={t("fees.from_hint", { month: monthName(data.running, lang) })}
          value={from} onChange={(e) => setFrom(e.currentTarget.value)} dir="ltr" maw={240} />
        <div>
          <Text size="sm" fw={600} mb={4}>{t("fees.default")}</Text>
          <Group gap="sm" align="flex-start">
            <SegmentedControl aria-label={t("fees.default")} value={mode} onChange={(v) => setMode(v as FeeMode)} data={modes} />
            {mode !== "none" && (
              <TextInput aria-label={t(mode === "fixed" ? "fees.value_fixed" : "fees.value_percent")} value={value} w={140} dir="ltr" inputMode="decimal"
                rightSection={<Text size="xs" c="dimmed">{mode === "fixed" ? "USD" : "%"}</Text>}
                error={bad(mode, value) ? t("fees.bad_value") : undefined} onChange={(e) => setValue(normalizeAmount(e.currentTarget.value))} />
            )}
          </Group>
        </div>
        {data.partners.length > 0 && (
          <Table verticalSpacing={6} aria-label={t("fees.own_title")}>
            <Table.Thead><Table.Tr><Table.Th>{t("fees.partner")}</Table.Th><Table.Th>{t("fees.own_title")}</Table.Th><Table.Th /></Table.Tr></Table.Thead>
            <Table.Tbody>
              {data.partners.map((p) => {
                const o = own[p.id] ?? { mode: "same" as Choice, value: "" };
                return (
                  <Table.Tr key={p.id}>
                    <Table.Td>{p.name}</Table.Td>
                    <Table.Td>
                      <Select aria-label={t("fees.own_of", { name: p.name })} size="xs" allowDeselect={false} value={o.mode} w={170}
                        onChange={(v) => setOwn({ ...own, [p.id]: { ...o, mode: (v as Choice) ?? "same" } })}
                        data={[{ value: "same", label: t("fees.same") }, ...modes]} />
                    </Table.Td>
                    <Table.Td>
                      {(o.mode === "fixed" || o.mode === "percent") && (
                        <TextInput aria-label={t("fees.own_value_of", { name: p.name })} size="xs" w={110} dir="ltr" inputMode="decimal" value={o.value}
                          rightSection={<Text size="xs" c="dimmed">{o.mode === "fixed" ? "USD" : "%"}</Text>}
                          error={bad(o.mode, o.value) ? " " : undefined}
                          onChange={(e) => setOwn({ ...own, [p.id]: { ...o, value: normalizeAmount(e.currentTarget.value) } })} />
                      )}
                    </Table.Td>
                  </Table.Tr>
                );
              })}
            </Table.Tbody>
          </Table>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button disabled={invalid} loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
