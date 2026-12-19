import { Badge, Button, Group, Stack, Table, Text } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { opsApi, type Device, type Rate } from "../../api/operations";
import { useAuth } from "../../auth/AuthProvider";
import type { Language } from "../../i18n";
import { useSection } from "../../section";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import { formatDateTime, formatDay, formatMoney, trimDecimal } from "../../lib/format";

const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;

/** The device records, active ones by default (the same query the old device list used). */
export const useDeviceRecords = (archived = false) =>
  useQuery({ queryKey: ["devices", "list", archived], queryFn: () => opsApi.devices(archived) });

export function rateSummary(t: (k: string) => string, r: Rate | null, lang: Language): string {
  if (!r) return t("devices.no_rate");
  const parts: string[] = [];
  if (r.rental_price) parts.push(`${r.rental_price_currency === "USD" ? formatMoney(r.rental_price, lang) : `${trimDecimal(r.rental_price)} ${r.rental_price_currency}`} / ${t(r.rental_price_period === "hour" ? "devices.per_hour" : "devices.per_day")}`);
  if (r.mining_algorithm) parts.push(`${r.mining_coin ?? ""} ${r.mining_algorithm}${r.target_hashrate ? ` ${trimDecimal(r.target_hashrate)} ${r.target_hashrate_unit}` : ""}`.trim());
  return parts.join(" · ") || t("devices.no_rate");
}

/** An archived machine's record: what it cost (its cards on a graphics machine), its prices over time
 *  and its maintenance log, with the one action left, restoring it. */
export function DeviceRecord({ device }: { device: Device }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const edit = useAuth().can("edit_operations");
  const qc = useQueryClient();
  const gpu = device.device_type !== "asic";
  const rates = useQuery({ queryKey: ["devices", "rates", device.id], queryFn: () => opsApi.rates(device.id) });
  const log = useQuery({ queryKey: ["devices", "maintenance", device.id], queryFn: () => opsApi.maintenance(device.id) });
  const restore = useMutation({
    mutationFn: () => opsApi.restoreDevice(device.id),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["devices"] }),
  });

  return (
    <Stack gap="md" aria-label={t("devices.record_of", { name: device.name })}>
      {edit && device.status === "archived" && (
        <Group gap="xs">
          <Button size="sm" variant="default" loading={restore.isPending} onClick={() => restore.mutate()}>{t("devices.restore")}</Button>
        </Group>
      )}
      <ErrorAlert error={restore.error} />

      <Stack gap={4}>
        <Text fw={600} size="sm">{t(gpu ? "devices.cards" : "devices.cost")} · <span className="gp-num">{formatMoney(device.total_cost_usd, lang)}</span></Text>
        {gpu && device.cards.length > 0 && (
          <Table.ScrollContainer minWidth={420}>
            <Table className="gp-compact" verticalSpacing={4} aria-label={t("devices.cards")}>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>{t("machinesUi.col_card")}</Table.Th>
                  <Table.Th>{t("machinesUi.col_price")}</Table.Th>
                  <Table.Th>{t("machinesUi.col_serial")}</Table.Th>
                  <Table.Th>{t("machinesUi.col_removed")}</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {device.cards.map((c) => (
                  <Table.Tr key={c.id} c={c.removed_on ? "dimmed" : undefined}>
                    <Table.Td><span dir="ltr">{c.name ?? c.model ?? t("common.none")}</span></Table.Td>
                    <Table.Td style={num}>{formatMoney(c.purchase_price_usd, lang)}</Table.Td>
                    <Table.Td dir="ltr">{c.serial_number ?? ""}</Table.Td>
                    <Table.Td>{c.removed_on && <Text size="xs">{t("devices.removed", { date: formatDay(c.removed_on, lang) })}</Text>}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
        <Text size="xs" c="dimmed">
          {t("devices.other_cost")}: {formatMoney(device.other_components_cost_usd, lang)} · {t("devices.assembly_cost")}: {formatMoney(device.assembly_cost_usd, lang)} · {t("devices.shipping_cost")}: {formatMoney(device.shipping_customs_cost_usd, lang)}
        </Text>
      </Stack>

      <Stack gap={4}>
        <Text fw={600} size="sm">{t("devices.rates")}</Text>
        <Text size="sm">{t("devices.current_rate")}: {rateSummary(t, device.current_rate, lang)}</Text>
        {rates.data?.length === 0 && <Text size="sm" c="dimmed">{t("devices.rates_none")}</Text>}
        {rates.data?.map((r) => (
          <Group key={r.id} gap="md" wrap="wrap" align="flex-start">
            <Text size="sm" style={num}>{formatDay(r.effective_from, lang)}</Text>
            <Text size="sm">{rateSummary(t, r, lang)}</Text>
          </Group>
        ))}
      </Stack>

      <Stack gap={4}>
        <Text fw={600} size="sm">{t("devices.maintenance")}</Text>
        {log.data?.length === 0 && <Text size="sm" c="dimmed">{t("devices.maintenance_none")}</Text>}
        {log.data?.map((m) => (
          <Group key={m.id} gap="md" wrap="wrap">
            <Text size="sm" style={num}>{formatDateTime(m.occurred_at, lang)}</Text>
            <Badge variant="light" color="gray">{t(`devices.mk_${m.kind}`)}</Badge>
            <Text size="sm">{m.description}</Text>
            {m.downtime_hours && <Text size="xs" c="dimmed" style={num}>{m.downtime_hours} h</Text>}
          </Group>
        ))}
      </Stack>
    </Stack>
  );
}

/** Archived machines, which have left the table: each with its record and a restore button. */
export function ArchivedMachines() {
  const { t } = useTranslation();
  const { section } = useSection();
  const q = useDeviceRecords(true);
  const archived = (q.data ?? []).filter((d) => d.archived_at && (d.device_type === "asic" ? "asic" : "gpu") === section);
  const [openId, setOpenId] = useState<number | null>(null);
  if (!archived.length) return null;
  return (
    <Stack gap="xs">
      <Text fw={600}>{t("devices.archived_title")}</Text>
      {archived.map((d) => (
        <Stack key={d.id} gap="xs">
          <Group gap="sm">
            <Button size="compact-sm" variant="subtle" onClick={() => setOpenId(openId === d.id ? null : d.id)} aria-expanded={openId === d.id}>{d.name}</Button>
            <Badge variant="light" color="gray">{t("devices.status_archived")}</Badge>
          </Group>
          {openId === d.id && <DeviceRecord device={d} />}
        </Stack>
      ))}
    </Stack>
  );
}
