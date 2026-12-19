import { Alert, Button, Checkbox, Group, Loader, Modal, Select, Stack, Table, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { opsApi, type EnteredCurrency, type Expense, type ExpenseAllocation, type ExpenseCategory, type Tariff } from "../../api/operations";
import { partnersApi } from "../../api/partners";
import { projectApi } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE, FormModal, optional, today, useSave } from "../../components/FormModal";
import { PartnerName } from "../../components/PartnerCard";
import { Panel } from "../../components/ui/Panel";
import { Editable, useEdits } from "../../edits/EditSession";
import type { Language } from "../../i18n";
import { formatMoney, kwhUnit, ltr, normalizeAmount, trimDecimal, voidReason } from "../../lib/format";
import { currencyCode, hasSubunit, localDecimals, localIsUsd, subunitFactor, usdPerLocal } from "../../lib/panel";
import { useSection } from "../../section";
import { BillPanel } from "../electricity/BillPanel";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
const CATEGORIES: ExpenseCategory[] = ["cooling", "maintenance", "internet", "rent", "hardware", "platform_fee", "other"];
const ALLOCATIONS: ExpenseAllocation[] = ["device_only", "equal_per_device", "by_device_cost", "shared_pool", "custom"];

/** An expense as entered: in the local currency with its dollars beside it, or in dollars. */
function ExpenseAmount({ x, lang }: { x: Expense; lang: Language }) {
  if (x.currency !== "LOCAL" || !x.amount) return <>{formatMoney(x.amount_usd, lang)}</>;
  return (
    <>
      <span dir="ltr">{`${Number(x.amount).toFixed(localDecimals())} ${currencyCode("LOCAL")}`}</span>
      <span className="gp-hint"> {formatMoney(x.amount_usd, lang)}</span>
    </>
  );
}

function monthRange(month: string): [string, string] {
  const [y, m] = month.split("-").map(Number);
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return [`${month}-01`, `${month}-${String(last).padStart(2, "0")}`];
}

/** «الكهرباء» in settings: the side's tariff (in the local currency's sub-unit per kWh, corrected in place in edit mode), what
 *  the rest of a card machine draws, where each partner's own price is set (their card), each project's
 *  bill with its payments and real bills, and the operating expenses with their forms. Everything the
 *  electricity page kept below its figures; the figures themselves are on the earnings page. */
export function ElectricityTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const edit = can("edit_operations");
  const { section } = useSection();
  const [month, setMonth] = useState(today().slice(0, 7));
  const [form, setForm] = useState<"tariff" | "expense" | null>(null);
  const [voiding, setVoiding] = useState<Expense | null>(null);
  const [deleting, setDeleting] = useState<Tariff | null>(null);
  const [from, to] = monthRange(month);
  // The same entry the earnings page reads: the local currency's rate for its sub-unit, and each project's bill.
  const overview = useQuery({ queryKey: ["ops", "electricity-overview", section, 30], queryFn: () => projectApi.electricityOverview(section, 30) });
  const tariffs = useQuery({ queryKey: ["ops", "tariffs"], queryFn: opsApi.tariffs });
  const expenses = useQuery({ queryKey: ["ops", "expenses", month], queryFn: () => opsApi.expenses(from, to) });
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false) });
  const partners = useQuery({ queryKey: ["partners", "list"], queryFn: partnersApi.partners });
  const deviceName = (id: number | null) => devices.data?.find((d) => d.id === id)?.name ?? "";
  // A bill on one machine goes with that machine; one split between machines says which side it's on.
  const sideOf = (x: Expense) => {
    const device = devices.data?.find((d) => d.id === x.device_id);
    if (device) return device.device_type === "asic" ? "asic" : "gpu";
    return x.allocation_detail?.kind === "asic" ? "asic" : "gpu";
  };
  const shownExpenses = expenses.data?.filter((x) => sideOf(x) === section);
  const shownTariffs = tariffs.data?.filter((x) => (x.kind ?? "gpu") === section);
  const peg = usdPerLocal(overview.data?.local_usd);
  const activePartners = partners.data?.filter((p) => p.is_active) ?? [];

  return (
    <div className="settings-body">
      <Panel title={t("electricity.tariffs")} hint={t(`section.electricity_${section}`)}
        actions={edit && <Button size="sm" variant="default" onClick={() => setForm("tariff")}>{t("electricity.add_tariff")}</Button>}>
        <Stack gap="lg">
          {tariffs.isPending ? <Loader size="sm" /> : shownTariffs?.length === 0 ? (
            <Alert color="warn" variant="light">{t("electricity.tariffs_none")}</Alert>
          ) : (
            <Table verticalSpacing="xs" aria-label={t("electricity.tariffs")} maw={620}>
              <Table.Tbody>
                {shownTariffs?.map((x, i) => (
                  <Table.Tr key={x.id} fw={i === 0 ? 600 : undefined}>
                    <Table.Td style={num}>{t("common.since")} {ltr(x.effective_from)}</Table.Td>
                    <Table.Td style={num}>
                      {peg || x.currency === "LOCAL" ? <TariffPrice tariff={x} peg={peg} canEdit={edit} /> : null}
                      {!localIsUsd() && <span className="gp-hint" dir="ltr"> {trimDecimal(x.usd_per_kwh)} USD/{kwhUnit(lang)}</span>}
                    </Table.Td>
                    <Table.Td><Text size="sm" c="dimmed">{x.notes}</Text></Table.Td>
                    {edit && <Table.Td ta="end"><Button size="compact-sm" variant="subtle" color="bad" onClick={() => setDeleting(x)}>{t("common.delete")}</Button></Table.Td>}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          )}
          {section === "gpu" && <Overhead canEdit={edit} />}
        </Stack>
      </Panel>

      <Panel title={t("settings.partner_prices")} hint={t("settings.partner_prices_hint")}>
        {partners.data && activePartners.length === 0 && <Text size="sm">{t("settings.no_partners")}</Text>}
        {activePartners.length > 0 && (
          <ul className="settings-partners" aria-label={t("settings.partner_prices")}>
            {activePartners.map((p) => <li key={p.id}><PartnerName id={p.id} name={p.name} /></li>)}
          </ul>
        )}
      </Panel>

      {overview.data && <BillPanel data={overview.data} />}

      <Panel title={t("electricity.expenses")}
        actions={edit && <Button size="sm" onClick={() => setForm("expense")}>{t("electricity.add_expense")}</Button>}>
        <Stack gap="xs">
          <TextInput type="month" label={t("electricity.month")} value={month} onChange={(e) => setMonth(e.currentTarget.value || month)} dir="ltr" maw={220} />
          <ErrorAlert error={expenses.error} />
          {shownExpenses?.length === 0 && <Text size="sm">{t("electricity.expenses_none")}</Text>}
          {!!shownExpenses?.length && (
            <Table.ScrollContainer minWidth={680}>
              <Table verticalSpacing="sm" aria-label={t("electricity.expenses")}>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>{t("common.date")}</Table.Th>
                    <Table.Th>{t("electricity.category")}</Table.Th>
                    <Table.Th>{t("devices.description")}</Table.Th>
                    <Table.Th>{t("electricity.allocation")}</Table.Th>
                    <Table.Th>{t("electricity.amount")}</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {shownExpenses?.map((x) => (
                    <Table.Tr key={x.id} c={x.voided_at ? "dimmed" : undefined}>
                      <Table.Td style={num}>{x.incurred_on}</Table.Td>
                      <Table.Td>{t(`electricity.cat_${x.category}`)}</Table.Td>
                      <Table.Td>{x.description}</Table.Td>
                      <Table.Td>{t(`electricity.al_${x.allocation}`)}{x.device_id ? ` — ${deviceName(x.device_id)}` : ""}</Table.Td>
                      <Table.Td style={{ ...num, textDecoration: x.voided_at ? "line-through" : undefined }}><ExpenseAmount x={x} lang={lang} /></Table.Td>
                      <Table.Td>
                        {x.voided_at ? <Text size="xs">{t("common.voided")}: {voidReason(x.void_reason, t)}</Text>
                          : edit && <Button size="compact-sm" variant="subtle" color="bad" onClick={() => setVoiding(x)}>{t("common.void")}</Button>}
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )}
        </Stack>
      </Panel>

      <TariffForm opened={form === "tariff"} onClose={() => setForm(null)} />
      <ExpenseForm opened={form === "expense"} onClose={() => setForm(null)} />
      <VoidExpense expense={voiding} onClose={() => setVoiding(null)} />
      <DeleteTariff tariff={deleting} onClose={() => setDeleting(null)} />
    </div>
  );
}

/** A tariff in the local currency's sub-unit per kWh (fils, halala, cents), as the owner reads it, or
 *  in the currency itself where it has none; in edit mode it is corrected in place and every day from
 *  its date is worked out again once the changes are saved. A tariff entered in the local currency is
 *  shown and kept as entered (the server turns it into dollars day by day); a dollar one is shown at
 *  today's rate. */
function TariffPrice({ tariff, peg, canEdit }: { tariff: Tariff; peg: number | null; canEdit: boolean }) {
  const { t } = useTranslation();
  const sub = hasSubunit();
  const scale = subunitFactor() ?? 1;
  const entered = tariff.currency === "LOCAL" && tariff.amount != null;
  const local = (entered ? Number(tariff.amount) : Number(tariff.usd_per_kwh) / (peg ?? 1)) * scale;
  const shown = trimDecimal(local.toFixed(sub ? 3 : localDecimals() + 3));
  const say = (value: string) => t(sub ? "edits.subunit_kwh" : "pay.pd_tariff_value", { value });
  const text = say(shown);
  if (!canEdit) return <b className="gp-num">{text}</b>;
  // A server that keeps the currency gets the price as typed; an older one gets dollars.
  const keeps = tariff.currency !== undefined;
  const price = (v: string) => keeps
    ? { amount: (Number(v) / scale).toFixed(10), currency: (localIsUsd() ? "USD" : "LOCAL") as EnteredCurrency }
    : ((Number(v) / scale) * (peg ?? 1)).toFixed(8);
  return (
    <Editable id={`tariff:${tariff.id}`} label={t("edits.l_tariff", { day: tariff.effective_from })} value={shown} before={text}
      suffix={t(sub ? "edits.subunit" : "pcard.local")}
      check={(typed) => { const v = normalizeAmount(typed); return DECIMAL_RE.test(v) && Number(v) >= 0 && (keeps ? Number(v) / scale < 100_000 : (Number(v) / scale) * (peg ?? 1) < 10); }}
      describe={say}
      save={(v) => () => opsApi.changeTariff(tariff.id, price(normalizeAmount(v)))}>
      <b className="gp-num">{text}</b>
    </Editable>
  );
}

/** What the rest of a graphics-card machine draws besides its cards (the sensors see only the cards). */
function Overhead({ canEdit }: { canEdit: boolean }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const q = useQuery({ queryKey: ["ops", "electricity-summary", "gpu"], queryFn: () => projectApi.electricity("gpu") });
  const [watts, setWatts] = useState<string | null>(null);
  const { editing } = useEdits();
  const save = useMutation({
    mutationFn: () => projectApi.setOverhead(Number(watts)),
    onSuccess: () => { setWatts(null); void qc.invalidateQueries({ queryKey: ["ops"] }); },
  });
  if (!q.data) return null;
  const now = String(Number(q.data.overhead_w));
  if (editing && canEdit) {
    // In edit mode it joins the other changes, saved with them under one password.
    return (
      <Stack gap={2}>
        <Text size="sm" fw={500}>{t("electricity.overhead")}:{" "}
          <Editable id="overhead" label={t("edits.l_overhead")} value={now} before={t("edits.watts", { value: now })}
            suffix="W" check={(v) => /^\d{1,5}$/.test(v)} describe={(v) => t("edits.watts", { value: v })}
            save={(v) => () => projectApi.setOverhead(Number(v))}>
            <b className="gp-num">{t("edits.watts", { value: now })}</b>
          </Editable>
        </Text>
        <Text size="xs" c="dimmed">{t("electricity.overhead_hint")}</Text>
      </Stack>
    );
  }
  return (
    <Group align="flex-end" gap="sm">
      <TextInput label={t("electricity.overhead")} description={t("electricity.overhead_hint")} w={320} maw="100%" dir="ltr" inputMode="numeric" disabled={!canEdit}
        value={watts ?? now} onChange={(x) => setWatts(x.currentTarget.value.replace(/\D/g, ""))} />
      {watts !== null && watts !== "" && <Button variant="default" loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>}
    </Group>
  );
}

function TariffForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { section } = useSection();
  const [day, setDay] = useState(today());
  const [rate, setRate] = useState("");
  const usdOnly = localIsUsd();
  const [picked, setUnit] = useState<"LOCAL" | "USD">("LOCAL");
  const unit = usdOnly ? "USD" : picked;
  const [notes, setNotes] = useState("");
  const power = useQuery({ queryKey: ["ops", "electricity-summary"], queryFn: () => projectApi.electricity(), enabled: opened });
  const peg = usdPerLocal(power.data?.local_usd);
  // Typed on a phone: Arabic digits, «٫» or a lone comma read as the plain number.
  const plain = normalizeAmount(rate);
  const usd = unit === "USD" ? plain : plain && peg ? (Number(plain) * peg).toFixed(8) : "";
  // Kept as typed, in its currency: a local price follows the rate day by day.
  const s = useSave(() => opsApi.addTariff({ kind: section, effective_from: day, amount: plain, currency: unit, notes: optional(notes) }), "ops",
    () => { setRate(""); onClose(); });
  const bad = rate !== "" && !DECIMAL_RE.test(plain);
  return (
    <FormModal title={`${t("electricity.add_tariff")}: ${t(`section.${section}`)}`} opened={opened} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (!rate || bad ? s.setError(t("common.invalid_amount")) : s.save())}>
      <TextInput type="date" label={t("devices.effective_from")} value={day} onChange={(e) => setDay(e.currentTarget.value)} dir="ltr" />
      <Group grow align="flex-start">
        <TextInput label={t("electricity.tariff_price")} value={rate} onChange={(e) => setRate(e.currentTarget.value.trim())} dir="ltr"
          inputMode="decimal" error={bad ? t("common.invalid_amount") : undefined} />
        {usdOnly ? (
          <TextInput label={t("electricity.tariff_unit")} value={`USD / ${kwhUnit(lang)}`} readOnly dir="ltr" />
        ) : (
          <Select label={t("electricity.tariff_unit")} value={unit} allowDeselect={false} onChange={(v) => setUnit((v as "LOCAL" | "USD") ?? "LOCAL")}
            data={[{ value: "LOCAL", label: `${currencyCode("LOCAL")} / ${kwhUnit(lang)}` }, { value: "USD", label: `USD / ${kwhUnit(lang)}` }]} />
        )}
      </Group>
      {unit === "LOCAL" && rate && !bad && usd && <Text size="xs" c="dimmed" dir="ltr" ta="start">= {trimDecimal(usd)} USD/{kwhUnit(lang)}</Text>}
      <TextInput label={t("common.notes")} value={notes} onChange={(e) => setNotes(e.currentTarget.value)} maxLength={2000} />
    </FormModal>
  );
}

function ExpenseForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const { section } = useSection();
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false), enabled: opened });
  const sameSide = (devices.data ?? []).filter((d) => (d.device_type === "asic" ? "asic" : "gpu") === section);
  const assets = useQuery({ queryKey: ["partners", "assets", section], queryFn: () => partnersApi.assets(section), enabled: opened });
  const usdOnly = localIsUsd();
  const [picked, setCurrency] = useState<EnteredCurrency>("LOCAL");
  const currency: EnteredCurrency = usdOnly ? "USD" : picked;
  const [f, setF] = useState({ incurred_on: today(), category: "cooling" as ExpenseCategory, description: "", amount_usd: "",
    allocation: "equal_per_device" as ExpenseAllocation, device_id: null as string | null, asset_id: null as string | null, reference: "", monthly: false });
  const [weights, setWeights] = useState<Record<number, string>>({});
  const s = useSave(() => opsApi.addExpense({
    incurred_on: f.incurred_on, category: f.category, description: f.description, amount: normalizeAmount(f.amount_usd), currency,
    allocation: f.allocation, reference: f.monthly ? `monthly:${Date.now()}` : optional(f.reference),
    ...(f.allocation === "device_only" && f.device_id ? { device_id: Number(f.device_id) } : {}),
    ...(f.allocation === "shared_pool" && f.asset_id ? { asset_id: Number(f.asset_id) } : {}),
    allocation_detail: { kind: section, ...(f.allocation === "custom" ? { device_weights: Object.fromEntries(Object.entries(weights).filter(([, w]) => w).map(([k, w]) => [k, normalizeAmount(w)])) } : {}) },
  }), "ops", () => { setF({ ...f, description: "", amount_usd: "" }); onClose(); });
  const bad = f.amount_usd !== "" && !DECIMAL_RE.test(normalizeAmount(f.amount_usd));
  const missing = !f.description.trim() || !f.amount_usd || (f.allocation === "device_only" && !f.device_id)
    || (f.allocation === "shared_pool" && !f.asset_id);
  return (
    <FormModal title={t("electricity.add_expense")} opened={opened} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (missing ? s.setError(t("common.required")) : bad ? undefined : s.save())}>
      <TextInput type="date" label={t("common.date")} value={f.incurred_on} onChange={(e) => setF({ ...f, incurred_on: e.currentTarget.value })} dir="ltr" />
      <Select label={t("electricity.category")} value={f.category} allowDeselect={false}
        onChange={(v) => setF({ ...f, category: (v as ExpenseCategory) ?? "other" })}
        data={CATEGORIES.map((c) => ({ value: c, label: t(`electricity.cat_${c}`) }))} />
      <TextInput label={t("devices.description")} value={f.description} onChange={(e) => setF({ ...f, description: e.currentTarget.value })} maxLength={2000} />
      <Group grow align="flex-start">
        <TextInput label={t("electricity.amount")} value={f.amount_usd} onChange={(e) => setF({ ...f, amount_usd: e.currentTarget.value.trim() })}
          dir="ltr" inputMode="decimal" error={bad ? t("common.invalid_amount") : undefined} />
        {!usdOnly && (
          <Select label={t("moneyUi.currency")} value={currency} allowDeselect={false} onChange={(v) => setCurrency((v as EnteredCurrency) ?? "LOCAL")}
            data={[{ value: "LOCAL", label: currencyCode("LOCAL") }, { value: "USD", label: "USD" }]} />
        )}
      </Group>
      <Checkbox label={t("electricity.monthly")} description={t("electricity.monthly_hint")} checked={f.monthly} onChange={(e) => setF({ ...f, monthly: e.currentTarget.checked })} />
      <Select label={t("electricity.allocation")} value={f.allocation} allowDeselect={false}
        onChange={(v) => setF({ ...f, allocation: (v as ExpenseAllocation) ?? "equal_per_device" })}
        data={ALLOCATIONS.map((a) => ({ value: a, label: t(`electricity.al_${a}`) }))} />
      {f.allocation === "device_only" && (
        <Select label={t("electricity.device")} value={f.device_id} onChange={(v) => setF({ ...f, device_id: v })}
          data={sameSide.map((d) => ({ value: String(d.id), label: d.name }))} />
      )}
      {f.allocation === "shared_pool" && (
        <Select label={t("electricity.pool")} value={f.asset_id} onChange={(v) => setF({ ...f, asset_id: v })}
          data={(assets.data ?? []).filter((a) => a.kind === "shared_pool").map((a) => ({ value: String(a.id), label: a.name }))} />
      )}
      {f.allocation === "custom" && sameSide.map((d) => (
        <TextInput key={d.id} label={`${t("electricity.weights")}: ${d.name}`} value={weights[d.id] ?? ""} dir="ltr" inputMode="decimal"
          onChange={(e) => setWeights({ ...weights, [d.id]: e.currentTarget.value.trim() })} />
      ))}
      <TextInput label={t("electricity.reference")} value={f.reference} onChange={(e) => setF({ ...f, reference: e.currentTarget.value })} maxLength={128} />
    </FormModal>
  );
}

function DeleteTariff({ tariff, onClose }: { tariff: Tariff | null; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const m = useMutation({
    mutationFn: () => opsApi.deleteTariff(tariff!.id),
    onSuccess: () => { void qc.invalidateQueries(); onClose(); },
  });
  return (
    <Modal opened={tariff !== null} onClose={onClose} title={t("electricity.delete_tariff")} centered>
      <Stack gap="sm">
        <ErrorAlert error={m.error} />
        {tariff && <Text size="sm" dir="auto">{t("electricity.delete_tariff_body", {
          price: tariff.currency === "LOCAL" && tariff.amount ? `${trimDecimal(tariff.amount)} ${currencyCode("LOCAL")}` : trimDecimal(tariff.usd_per_kwh),
          day: ltr(tariff.effective_from) })}</Text>}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button color="bad" loading={m.isPending} onClick={() => m.mutate()}>{t("common.delete")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

function VoidExpense({ expense, onClose }: { expense: Expense | null; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [reason, setReason] = useState("");
  const m = useMutation({
    mutationFn: () => opsApi.voidExpense(expense!.id, reason),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["ops"] }); setReason(""); onClose(); },
  });
  return (
    <Modal opened={expense !== null} onClose={onClose} title={t("common.void")} centered>
      <Stack gap="sm">
        <ErrorAlert error={m.error} />
        <TextInput label={t("common.reason")} value={reason} onChange={(e) => setReason(e.currentTarget.value)} maxLength={2000} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button color="bad" disabled={!reason.trim()} loading={m.isPending} onClick={() => m.mutate()}>{t("common.void")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}
