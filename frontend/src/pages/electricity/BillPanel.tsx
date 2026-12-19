import { Alert, Badge, Button, Checkbox, Group, Loader, Modal, SegmentedControl, Stack, Table, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertCircle, IconCircleCheck } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { projectApi, type BillCurrency, type BillInput, type ElectricityBill, type ElectricityOverview } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE, today } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import { StatusPill } from "../../components/ui/StatusPill";
import type { Language } from "../../i18n";
import { errorMessage, formatCost, formatMoney, ltr, normalizeAmount, voidReason } from "../../lib/format";
import { formatKwh } from "../../lib/figures";
import { electricityPaying, PayForm, type Paying } from "../overview/PayForm";
import { currencyCode, isLocalCode, localDecimals, localIsUsd } from "../../lib/panel";

const owes = (v: string) => Number(v) >= 0.005;
const hasGap = (v: string | null | undefined) => Math.abs(Number(v ?? 0)) >= 0.005;
/** «الباقي» for a real gap below the panel's figure, else «الفرق» (a gap under half a cent is no gap). */
const gapKey = (v: string | null | undefined) =>
  hasGap(v) && Number(v) < 0 ? "electricity.page.bill_rest" : "electricity.page.bill_gap";
/** The gap's size, unsigned (the word says which way it goes); a negligible gap is 0. */
const gapAmount = (v: string | null | undefined) => (hasGap(v) ? Math.abs(Number(v)).toFixed(2) : "0");
const percentText = (v: string | null) => (v === null ? "" : `${Number(v).toFixed(Number(v) % 1 === 0 ? 0 : 1)}%`);
type BillRow = ElectricityOverview["bill"][number];

/** The month before today's, as the usual period of a bill. */
function lastMonth(): [string, string] {
  const [y, m] = today().split("-").map(Number);
  const first = new Date(Date.UTC(y, m - 2, 1));
  const last = new Date(Date.UTC(y, m - 1, 0));
  return [first.toISOString().slice(0, 10), last.toISOString().slice(0, 10)];
}

/** Each project's bill from the start, as the partners page has it, with its "paid" button, the
 *  real bills entered (spec 2026-11-27, Part 3) and the action to enter one. */
export function BillPanel({ data }: { data: ElectricityOverview }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const manage = useAuth().can("manage_partners");
  const [paying, setPaying] = useState<Paying | null>(null);
  const [entering, setEntering] = useState<BillRow | null>(null);
  const [voiding, setVoiding] = useState<ElectricityBill | null>(null);
  const money = (v: string) => formatMoney(v, lang);
  const bills = data.bills ?? [];

  return (
    <div id="bill">
      <Panel title={t("electricity.page.bill_title")} hint={t("electricity.page.bill_hint")}
        actions={<span className="gp-hint">{t("pay.electricity_due")}: <b className="gp-num partners-left">{money(data.bill_due_usd)}</b></span>}>
        {data.bill.length === 0 ? <p className="gp-hint">{t("electricity.page.bill_none")}</p> : (
          <Table.ScrollContainer minWidth={640}>
            <Table verticalSpacing="xs" className="gp-compact" aria-label={t("electricity.page.bill_title")}>
              <Table.Thead><Table.Tr>
                <Table.Th>{t("pay.project")}</Table.Th>
                <Table.Th>{t("pay.use")}</Table.Th>
                <Table.Th title={t("electricity.page.bill_cost_hint")}>{t("electricity.page.bill_cost")}</Table.Th>
                <Table.Th>{t("electricity.page.bill_paid")}</Table.Th>
                <Table.Th>{t("electricity.page.bill_due")}</Table.Th>
                <Table.Th>{t("electricity.page.bill_status")}</Table.Th>
                {manage && <Table.Th aria-label={t("pay.mark_paid")} />}
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {data.bill.map((e) => (
                  <Table.Tr key={e.project_id}>
                    <Table.Td fw={600}>{e.project}</Table.Td>
                    <Table.Td>{t("home.kwh", { value: formatKwh(e.kwh, lang) })}</Table.Td>
                    <Table.Td>
                      <span className="gp-num">{formatCost(e.cost_usd, lang)}</span>
                      {hasGap(e.gap_usd) && <div className="estimate-part" title={t("common.bill_gap_hint")}>{t(Number(e.gap_usd) < 0 ? "electricity.page.bill_rest_of" : "electricity.page.bill_gap_of", { amount: money(gapAmount(e.gap_usd)) })}</div>}
                    </Table.Td>
                    <Table.Td><span className="gp-num">{money(e.paid_usd)}</span></Table.Td>
                    <Table.Td fw={700}><span className="gp-num">{formatCost(e.due_usd, lang)}</span></Table.Td>
                    <Table.Td>
                      {owes(e.due_usd)
                        ? <StatusPill tone="warn" icon={<IconAlertCircle size={14} stroke={2} />} label={t("electricity.page.bill_owed")} />
                        : <StatusPill tone="good" icon={<IconCircleCheck size={14} stroke={2} />} label={t("electricity.page.bill_settled")} />}
                    </Table.Td>
                    {manage && (
                      <Table.Td>
                        <Group gap={6} wrap="wrap">
                          <Button size="sm" variant="default" disabled={!owes(e.due_usd)} onClick={() => setPaying(electricityPaying(t, { projectId: e.project_id, project: e.project, due: e.due_usd }))}>{t("pay.mark_paid")}</Button>
                          <Button size="sm" variant="subtle" disabled={!e.partners?.length} onClick={() => setEntering(e)}>{t("electricity.page.bill_enter")}</Button>
                        </Group>
                      </Table.Td>
                    )}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
        <p className="gp-hint gp-note">{t("pay.electricity_note")}</p>
        {(bills.length > 0 || manage) && (
          <section aria-label={t("electricity.page.bills_title")} className="elec-bills">
            <Text fw={700} size="sm" mt="sm">{t("electricity.page.bills_title")}</Text>
            {bills.length === 0 ? <p className="gp-hint">{t("electricity.page.bills_none")}</p> : (
              <Stack gap="xs" mt={4}>
                {bills.map((b) => <BillItem key={b.id} bill={b} manage={manage} onVoid={() => setVoiding(b)} />)}
              </Stack>
            )}
          </section>
        )}
      </Panel>
      <PayForm paying={paying} onClose={() => setPaying(null)} />
      {entering && <BillForm row={entering} onClose={() => setEntering(null)} />}
      <VoidBill bill={voiding} onClose={() => setVoiding(null)} />
    </div>
  );
}

function BillItem({ bill, manage, onVoid }: { bill: ElectricityBill; manage: boolean; onVoid: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const money = (v: string) => formatMoney(v, lang);
  const voided = bill.voided_at !== null;
  // Unsigned, with the verb saying which way it goes: «يحصل على $4.20» / «يتحمل $1.50».
  const partnerGap = (v: string) => (hasGap(v)
    ? `${t(Number(v) < 0 ? "electricity.page.bill_gets" : "electricity.page.bill_pays")} ${ltr(money(gapAmount(v)))}`
    : ltr(money("0")));
  return (
    <article className="gp-panel" style={{ padding: "8px 12px" }} aria-label={`${bill.project ?? ""} ${bill.period_start} – ${bill.period_end}`}>
      <Group justify="space-between" gap="xs" wrap="wrap">
        <Text size="sm" fw={600}>
          {bill.project} · <span dir="ltr">{bill.period_start} – {bill.period_end}</span>
          {voided && <Badge ms={6} color="gray" variant="light">{t("electricity.page.bill_voided")}</Badge>}
        </Text>
        {manage && !voided && <Button size="compact-sm" variant="subtle" color="bad" onClick={onVoid}>{t("electricity.page.bill_void")}</Button>}
      </Group>
      <Text size="sm" c={voided ? "dimmed" : undefined}>
        {t("electricity.page.bill_real")}: <span className="gp-num" dir="ltr">{isLocalCode(bill.currency) && !localIsUsd() ? `${Number(bill.amount).toFixed(localDecimals())} ${currencyCode("LOCAL")}` : money(bill.amount)}</span>
        {isLocalCode(bill.currency) && !localIsUsd() && <> · <span className="gp-num">{money(bill.amount_usd)}</span></>}
        {!voided && bill.panel_usd !== null && <> · {t("electricity.page.bill_panel_figure")}: <span className="gp-num">{money(bill.panel_usd)}</span></>}
        {!voided && bill.gap_usd !== null && <> · {t(gapKey(bill.gap_usd))}: <b className="gp-num">{money(gapAmount(bill.gap_usd))}</b></>}
      </Text>
      <Text size="xs" c="dimmed">
        {t("electricity.page.bill_partners_col")}: {bill.partners.map((p) =>
          `${p.name ?? p.partner_id} ${percentText(p.percent)}${p.gap_usd !== null ? ` ${partnerGap(p.gap_usd)}` : ""}`).join(" · ")}
      </Text>
      {voided && bill.void_reason && <Text size="xs" c="dimmed">{t("common.reason")}: {voidReason(bill.void_reason, t)}</Text>}
      {bill.not_landed && <Text size="xs" c="bad">{t("electricity.page.bill_not_landed")}</Text>}
    </article>
  );
}

/** The real bill for one project: period, amount in the local currency or USD and the partners who share the gap
 *  (all ticked by default), with what saving it would do before it is saved. */
function BillForm({ row, onClose }: { row: BillRow; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const money = (v: string) => formatMoney(v, lang);
  const qc = useQueryClient();
  const [defaultFrom, defaultTo] = lastMonth();
  const [from, setFrom] = useState(defaultFrom);
  const [to, setTo] = useState(defaultTo);
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState<BillCurrency>(localIsUsd() ? "USD" : "LOCAL");
  const partners = row.partners ?? [];
  const [ticked, setTicked] = useState<number[]>(partners.map((p) => p.id));
  const plain = normalizeAmount(amount); // Arabic digits, «٫» or a lone comma read as the plain number
  const bad = amount !== "" && (!DECIMAL_RE.test(plain) || Number(plain) <= 0);
  const ready = !!from && !!to && from <= to && amount !== "" && !bad && ticked.length > 0;
  const input: BillInput = { project_id: row.project_id, period_start: from, period_end: to, amount: plain, currency, partner_ids: ticked };
  const preview = useQuery({
    queryKey: ["ops", "bill-preview", input], queryFn: () => projectApi.previewBill(input), enabled: ready, retry: false,
  });
  const save = useMutation({
    mutationFn: () => projectApi.enterBill(input),
    onSuccess: () => {
      void qc.invalidateQueries();
      notifications.show({ message: t("common.saved") });
      onClose();
    },
  });
  const p = preview.data;
  const gap = p ? Number(p.gap_usd) : 0;
  return (
    <Modal opened onClose={onClose} title={t("electricity.page.bill_enter_title", { name: row.project })} centered>
      <form noValidate aria-label={t("electricity.page.bill_enter_title", { name: row.project })} onSubmit={(e) => { e.preventDefault(); if (ready && p) save.mutate(); }}>
        <Stack gap="sm">
          {save.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, save.error)}</Alert>}
          <Group grow align="flex-start" wrap="wrap">
            <TextInput type="date" label={t("electricity.page.bill_from")} value={from} max={today()} onChange={(e) => setFrom(e.currentTarget.value)} dir="ltr" miw={140} />
            <TextInput type="date" label={t("electricity.page.bill_to")} value={to} max={today()} onChange={(e) => setTo(e.currentTarget.value)} dir="ltr" miw={140} />
          </Group>
          <Group grow align="flex-end" wrap="wrap">
            <TextInput label={t("electricity.page.bill_amount")} value={amount} onChange={(e) => setAmount(e.currentTarget.value.trim())} dir="ltr"
              inputMode="decimal" error={bad ? t("common.invalid_amount") : undefined} miw={140} />
            {!localIsUsd() && <SegmentedControl aria-label={t("electricity.page.bill_currency")} value={currency} onChange={(v) => setCurrency(v as BillCurrency)}
              data={[{ value: "LOCAL", label: currencyCode("LOCAL") }, { value: "USD", label: "USD" }]} />}
          </Group>
          {currency === "LOCAL" && !localIsUsd() && <Text size="xs" c="dimmed">{t("electricity.page.bill_rate_note")}</Text>}
          <Checkbox.Group label={t("electricity.page.bill_partners")} description={t("electricity.page.bill_partners_hint")}
            value={ticked.map(String)} onChange={(v) => setTicked(partners.filter((x) => v.includes(String(x.id))).map((x) => x.id))}>
            <Stack gap={4} mt={6}>
              {partners.map((x) => <Checkbox key={x.id} value={String(x.id)} label={t("electricity.page.bill_share", { name: x.name, percent: percentText(x.percent) })} />)}
            </Stack>
          </Checkbox.Group>

          <section aria-label={t("electricity.page.bill_preview")} className="gp-panel" style={{ padding: "8px 12px" }}>
            <Text size="sm" fw={700}>{t("electricity.page.bill_preview")}</Text>
            {!ready ? <Text size="xs" c="dimmed">{t("electricity.page.bill_preview_wait")}</Text>
              : preview.isPending ? <Loader size="xs" />
              : preview.error ? <Alert color="bad" variant="light" role="alert">{errorMessage(t, preview.error)}</Alert>
              : p && (
                <Stack gap={2}>
                  <Text size="sm">{t("electricity.page.bill_panel_figure")}: <span className="gp-num">{money(p.panel_usd)}</span></Text>
                  <Text size="sm">{t("electricity.page.bill_real")}: <span className="gp-num">{money(p.bill_usd)}</span></Text>
                  <Text size="sm" fw={700} data-testid="bill-gap-line">{t(gapKey(p.gap_usd))}: <span className="gp-num">{money(gapAmount(p.gap_usd))}</span>
                    {hasGap(p.gap_usd) && <Text span size="xs" c="dimmed" fw={400}> · {t(gap > 0 ? "electricity.page.bill_gap_charge" : "electricity.page.bill_gap_credit")}</Text>}
                  </Text>
                  <Table verticalSpacing={2} aria-label={t("electricity.page.bill_partners")}>
                    <Table.Tbody>
                      {p.partners.map((x) => (
                        <Table.Tr key={x.partner_id}>
                          <Table.Td>{t("electricity.page.bill_share", { name: x.name ?? x.partner_id, percent: percentText(x.percent) })}
                            {x.joined_after && <Text size="xs" c="warn">{t("electricity.page.bill_joined_after")}</Text>}</Table.Td>
                          <Table.Td ta="end">{hasGap(x.gap_usd) && <Text span size="xs" c="dimmed">{t(Number(x.gap_usd) < 0 ? "electricity.page.bill_gets" : "electricity.page.bill_pays")} </Text>}
                            <span className="gp-num">{money(String(Math.abs(Number(x.gap_usd))))}</span></Table.Td>
                        </Table.Tr>
                      ))}
                    </Table.Tbody>
                  </Table>
                </Stack>
              )}
          </section>
          <Group justify="flex-end" mt="xs">
            <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" disabled={!ready || !p} loading={save.isPending}>{t("common.save")}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

function VoidBill({ bill, onClose }: { bill: ElectricityBill | null; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const m = useMutation({
    mutationFn: () => projectApi.voidBill(bill!.id, reason.trim()),
    onSuccess: () => { void qc.invalidateQueries(); setReason(""); onClose(); },
  });
  return (
    <Modal opened={bill !== null} onClose={onClose} title={t("electricity.page.bill_void_title", { name: bill?.project ?? "" })} centered>
      <Stack gap="sm">
        {m.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, m.error)}</Alert>}
        <Text size="sm">{t("electricity.page.bill_void_note")}</Text>
        <TextInput label={t("common.reason")} value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={2000} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button color="bad" disabled={!reason.trim()} loading={m.isPending} onClick={() => m.mutate()}>{t("electricity.page.bill_void")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
