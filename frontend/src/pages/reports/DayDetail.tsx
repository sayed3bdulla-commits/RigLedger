import { Group, Loader, Modal, Stack, Table, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { api } from "../../api/client";
import { BillGapPart } from "../../components/BillGapPart";
import { EstimatePart } from "../../components/EstimateTag";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import { PartnerName, usePartnerCard } from "../../components/PartnerCard";
import type { Language } from "../../i18n";
import { formatCost, formatMoney, kwhUnit, ltr } from "../../lib/format";
import { n, num, percentText, qty, type Partner, type ProjectShare } from "./shared";

interface Detail {
  devices: Array<Record<string, string> & { device_name: string; device_id: string }>;
  by_project?: ProjectShare[];
  expenses: Array<{ id: number; description: string; amount_usd: string }>;
  /** A real electricity bill whose period ends this day: its gap, in the partners' shares. */
  electricity_bill_gap?: string;
}

/** One day behind the report: each machine's result and each partner's share, then the expenses. */
export function DayDetail({ day, kind, partners, partnerId, onClose }: { day: string | null; kind: string; partners: Partner[]; partnerId: string | null; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const detail = useQuery({ queryKey: ["reports", "day", day, kind], enabled: !!day, queryFn: () => api<Detail>(`/api/reports/day/${day}?kind=${kind}`) });
  const money = (v: string | number) => formatMoney(String(v), lang);
  const name = (id: number) => partners.find((p) => p.id === id)?.name ?? String(id);
  const devices = (detail.data?.devices ?? []).filter((d) => [d.rental_revenue_actual, d.mining_revenue_actual, d.mining_revenue_estimate, d.electricity_cost, d.other_expenses, d.energy_kwh_measured, d.energy_kwh_estimated].some((v) => n(v) !== 0));
  // A partner card opened from this window takes Escape for itself: one press closes only the card.
  const card = usePartnerCard();
  const shares = (detail.data?.by_project ?? []).filter((s) => (!partnerId || String(s.partner_id) === partnerId) && Math.abs(n(s.net_usd)) >= 0.005);
  return (
    <Modal opened={!!day} onClose={onClose} closeOnEscape={!card.isOpen} size="lg" title={t("reports.detail_title", { day: day ? ltr(day) : "" })}>
      <ErrorAlert error={detail.error} />
      {detail.isPending ? <Loader size="sm" /> : detail.data && (
        <Stack gap="lg">
          <Stack gap="xs">
            <Text fw={700}>{t("reports.day_devices")}</Text>
            <BillGapPart usd={detail.data.electricity_bill_gap} />
            <Table.ScrollContainer minWidth={480}>
              <Table verticalSpacing="xs" aria-label={t("reports.day_devices")}>
                <Table.Thead><Table.Tr>
                  <Table.Th>{t("reports.device")}</Table.Th><Table.Th>{t("reports.rental_col")}</Table.Th><Table.Th>{t("reports.mining_col")}</Table.Th>
                  <Table.Th>{t("reports.electricity_cost")}</Table.Th><Table.Th>{t("reports.net_profit_actual")}</Table.Th>
                </Table.Tr></Table.Thead>
                <Table.Tbody>
                  {devices.map((d) => {
                    const kwh = n(d.energy_kwh_measured) + n(d.energy_kwh_estimated);
                    const pending = n(d.mining_revenue_unconfirmed);
                    return (
                      <Table.Tr key={String(d.device_id)}>
                        <Table.Td fw={600}>{d.device_name}</Table.Td>
                        <Table.Td style={num}>{money(d.rental_revenue_actual)}</Table.Td>
                        <Table.Td style={num}>{money(n(d.mining_revenue_actual) + pending)}<EstimatePart usd={d.mining_estimate_hashrate} /></Table.Td>
                        <Table.Td style={num}>{formatCost(d.electricity_cost, lang)}{kwh > 0 && <Text size="xs" c="dimmed" dir="ltr" ta="start">{qty(String(kwh))} {kwhUnit(lang)}</Text>}</Table.Td>
                        <Table.Td style={num} fw={700}>{money(d.net_profit_actual)}</Table.Td>
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Stack>
          {shares.length > 0 && (
            <Stack gap="xs">
              <Text fw={700}>{t("reports.day_shares")}</Text>
              <Table verticalSpacing="xs" aria-label={t("reports.day_shares")}>
                <Table.Thead><Table.Tr>
                  {!partnerId && <Table.Th>{t("reports.share_partner")}</Table.Th>}
                  <Table.Th>{t("reports.share_project")}</Table.Th><Table.Th>{t("reports.share_percent")}</Table.Th><Table.Th>{t("reports.share_amount")}</Table.Th>
                </Table.Tr></Table.Thead>
                <Table.Tbody>
                  {shares.map((s) => (
                    <Table.Tr key={`${s.partner_id}-${s.project_id}`}>
                      {!partnerId && <Table.Td fw={600}><PartnerName id={s.partner_id} name={name(s.partner_id)} /></Table.Td>}
                      <Table.Td>{s.project}</Table.Td>
                      <Table.Td style={num}>{percentText(s.percent)}</Table.Td>
                      <Table.Td style={num} fw={700}>{money(s.net_usd)}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Stack>
          )}
          {!!detail.data.expenses.length && (
            <Stack gap={4}>
              <Text fw={700}>{t("reports.detail_expenses")}</Text>
              {detail.data.expenses.map((e) => <Group key={e.id} justify="space-between"><Text size="sm">{e.description}</Text><Text size="sm" style={num}>{money(e.amount_usd)}</Text></Group>)}
            </Stack>
          )}
        </Stack>
      )}
    </Modal>
  );
}
