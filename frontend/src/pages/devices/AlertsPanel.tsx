import { Accordion, Alert, Badge, Button, Group, Select, Stack, Switch, Table, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { intApi, type AlertRow, type DeviceNow } from "../../api/integrations";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE, FormModal, useSave } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatDateTime, normalizeAmount, trimDecimal } from "../../lib/format";
import { useSection, type Section } from "../../section";
import { REFRESH_MS } from "../../lib/figures";

const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
export const DEFAULT_TEMP_LIMIT = 85; // where the scale marks caution when no rule has been set

export const onSide = (d: DeviceNow, section: Section) => (d.device_type === "asic" ? "asic" : "gpu") === section;

/** The alerts of this side, with the same query (and poll) the whole page shares. Only an alert
 *  known to belong to the other side is left out, so no warning can ever go missing. */
export function useSideAlerts(section: Section, devices: DeviceNow[] | undefined) {
  const alerts = useQuery({ queryKey: ["int", "alerts"], queryFn: intApi.alerts, refetchInterval: REFRESH_MS });
  const shown = alerts.data?.filter((a) => !(devices ?? []).some((d) => d.id === a.device_id && !onSide(d, section)));
  return { alerts, shown };
}

/** The temperature where a card's scale marks caution: the enabled heat rule, else 85 °C. */
export function useTempLimit() {
  const rules = useQuery({ queryKey: ["int", "rules"], queryFn: intApi.rules });
  const heatRule = rules.data?.find((r) => r.kind === "temperature_high" && r.is_enabled && r.threshold);
  return heatRule ? Number(heatRule.threshold) : DEFAULT_TEMP_LIMIT;
}

/** Open alerts with acknowledge, and the alert rules collapsed underneath (moved from the
 *  monitoring page). */
export function AlertsPanel({ devices }: { devices: DeviceNow[] | undefined }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const edit = can("edit_operations");
  const qc = useQueryClient();
  const { section } = useSection();
  const { shown } = useSideAlerts(section, devices);
  const ack = useMutation({ mutationFn: intApi.ack, onSuccess: () => void qc.invalidateQueries({ queryKey: ["int", "alerts"] }) });

  return (
    <Panel title={t("monitoring.alerts")}>
      <Stack gap="xs">
        {shown?.length === 0 && <Text size="sm">{t("monitoring.no_alerts")}</Text>}
        {shown?.map((a: AlertRow) => (
          <Alert key={a.id} color={a.severity === "critical" ? "bad" : a.severity === "warning" ? "warn" : "brand"} variant="light">
            <Group justify="space-between" wrap="nowrap" align="flex-start">
              <Stack gap={2}>
                <Text size="sm" fw={600}>{t(`monitoring.kind_${a.kind}`)}</Text>
                <Text size="sm">{a.message}</Text>
                <Text size="xs" c="dimmed">{formatDateTime(a.triggered_at, lang)}</Text>
              </Stack>
              {edit && !a.acknowledged_at && <Button size="sm" variant="default" onClick={() => ack.mutate(a.id)}>{t("monitoring.ack")}</Button>}
              {a.acknowledged_at && <Badge variant="outline" color="gray">{t("monitoring.acked")}</Badge>}
            </Group>
          </Alert>
        ))}
        <Accordion variant="default" chevronPosition="left">
          <Accordion.Item value="rules">
            <Accordion.Control>{t("monitoring.rules")}</Accordion.Control>
            <Accordion.Panel><Rules devices={devices ?? []} /></Accordion.Panel>
          </Accordion.Item>
        </Accordion>
      </Stack>
    </Panel>
  );
}

function Rules({ devices }: { devices: DeviceNow[] }) {
  const { t } = useTranslation();
  const { can } = useAuth();
  const edit = can("edit_operations");
  const qc = useQueryClient();
  const rules = useQuery({ queryKey: ["int", "rules"], queryFn: intApi.rules });
  const [addRule, setAddRule] = useState(false);
  const toggle = useMutation({
    mutationFn: ({ id, on }: { id: number; on: boolean }) => intApi.editRule(id, { is_enabled: on }),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["int", "rules"] }),
  });
  const deviceName = (id: number | null) => devices.find((d) => d.id === id)?.name ?? t("monitoring.all_devices");
  return (
    <Stack gap="xs">
      <Group justify="space-between" align="flex-end">
        <Text size="sm" c="dimmed" maw={620}>{t("monitoring.rules_note")}</Text>
        {edit && <Button variant="default" size="sm" onClick={() => setAddRule(true)}>{t("monitoring.add_rule")}</Button>}
      </Group>
      {rules.data?.length === 0 && <Text size="sm">{t("monitoring.no_rules")}</Text>}
      {!!rules.data?.length && (
        <Table.ScrollContainer minWidth={480}>
          <Table className="gp-compact" aria-label={t("monitoring.rules")}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>{t("monitoring.kind")}</Table.Th>
                <Table.Th>{t("machinesUi.col_machine")}</Table.Th>
                <Table.Th>{t("monitoring.threshold")}</Table.Th>
                <Table.Th>{t("monitoring.enabled")}</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {rules.data.map((r) => (
                <Table.Tr key={r.id}>
                  <Table.Td>{t(`monitoring.kind_${r.kind}`)}</Table.Td>
                  <Table.Td>{deviceName(r.device_id)}</Table.Td>
                  <Table.Td style={num} dir="ltr">{r.threshold ? trimDecimal(r.threshold) : "—"} {t(`monitoring.unit_${r.kind}`)}</Table.Td>
                  <Table.Td>
                    <Switch checked={r.is_enabled} disabled={!edit} aria-label={`${t("monitoring.enabled")}: ${t(`monitoring.kind_${r.kind}`)} · ${deviceName(r.device_id)}`}
                      onChange={(e) => toggle.mutate({ id: r.id, on: e.currentTarget.checked })} />
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      <RuleForm opened={addRule} onClose={() => setAddRule(false)} devices={devices} />
    </Stack>
  );
}

const KINDS = ["temperature_high", "device_offline", "mining_stopped", "hashrate_low"];

function RuleForm({ opened, onClose, devices }: { opened: boolean; onClose: () => void; devices: DeviceNow[] }) {
  const { t } = useTranslation();
  const [f, setF] = useState({ kind: "temperature_high", device: "", threshold: "", severity: "warning" });
  const s = useSave(() => intApi.addRule({
    kind: f.kind, severity: f.severity,
    ...(f.device ? { device_id: Number(f.device) } : {}),
    ...(f.threshold ? { threshold: normalizeAmount(f.threshold) } : {}),
  }), "int", () => { setF({ ...f, threshold: "" }); onClose(); });
  const bad = f.threshold !== "" && !DECIMAL_RE.test(normalizeAmount(f.threshold));
  const needs = f.kind === "temperature_high" && !f.threshold;
  return (
    <FormModal title={t("monitoring.add_rule")} opened={opened} onClose={onClose} error={s.error} busy={s.busy} submitLabel={t("machinesUi.add_rule_submit")}
      onSubmit={() => (needs ? s.setError(t("common.required")) : bad ? s.setError(t("common.invalid_amount")) : s.save())}>
      <Select label={t("monitoring.kind")} value={f.kind} allowDeselect={false} onChange={(v) => setF({ ...f, kind: v ?? f.kind })}
        data={KINDS.map((k) => ({ value: k, label: t(`monitoring.kind_${k}`) }))} />
      <Select label={t("monitoring.device")} value={f.device || null} clearable placeholder={t("monitoring.all_devices")}
        onChange={(v) => setF({ ...f, device: v ?? "" })} data={devices.map((d) => ({ value: String(d.id), label: d.name }))} />
      {f.kind !== "mining_stopped" && (
        <TextInput label={`${t("monitoring.threshold")} (${t(`monitoring.unit_${f.kind}`)})`} value={f.threshold} dir="ltr" inputMode="decimal"
          description={t(`monitoring.threshold_${f.kind}`)} onChange={(e) => setF({ ...f, threshold: e.currentTarget.value.trim() })} />
      )}
      <Select label={t("monitoring.severity")} value={f.severity} allowDeselect={false} onChange={(v) => setF({ ...f, severity: v ?? f.severity })}
        data={["info", "warning", "critical"].map((x) => ({ value: x, label: t(`monitoring.sev_${x}`) }))} />
    </FormModal>
  );
}
