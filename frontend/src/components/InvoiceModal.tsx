import { Alert, Anchor, Badge, Button, Group, Loader, Modal, Table, Text, TextInput } from "@mantine/core";
import { IconCircleCheck, IconDownload, IconPaperclip, IconRefresh } from "@tabler/icons-react";
import type { TFunction } from "i18next";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { partnersApi, type InvoiceData, type SavedInvoice } from "../api/partners";
import { useAuth } from "../auth/AuthProvider";
import type { Language } from "../i18n";
import { formatDay, formatMoney, isLoss, kwhUnit, locale, monthName } from "../lib/format";
import { formatNumber, n, useScheme } from "../lib/figures";
import { useSection } from "../section";
import { hasSubunit, localDecimals, localIsUsd, panelZone, subunitFactor } from "../lib/panel";
import { InvoiceNotes } from "./InvoiceNotes";
import { seriesColor } from "./ui/series";
import { FigureTile } from "./ui/FigureTile";
import { Facts, RingCard } from "./ui/RingCard";
import { ErrorAlert } from "./ui/ErrorAlert";

/** Whose invoice for which month; `justPaid` when it opens right after «تم الدفع». */
export interface InvoiceTarget { partnerId: number; name: string; month: string; justPaid?: boolean }

/** An invoice that isn't final is read again every minute, so it shows the books as they are. */
const LIVE_MS = 60_000;

/** «تاريخ الاستحقاق 1 ديسمبر 2026 · بقي يومان», or how long ago it was. */
export function dueText(t: TFunction, lang: Language, dueOn: string, daysLeft: number): string {
  const day = formatDay(dueOn, lang);
  if (daysLeft > 0) return t("duesPage.due_in", { day, count: daysLeft });
  if (daysLeft === 0) return t("duesPage.due_today", { day });
  return t("duesPage.due_ago", { day, count: -daysLeft });
}
const OTHER = 99; // seriesColor past the palette: the grey of "the rest"

/** A price per kWh or a rate: at least `min` decimals (3 by default; a local price takes the
 *  currency's own places), at most 6, trailing zeros dropped. */
export function rateText(v: string | null | undefined, min = 3): string {
  if (v === null || v === undefined) return "—";
  const fixed = Number(v).toFixed(6).replace(/0+$/, "");
  const [whole, frac = ""] = fixed.split(".");
  const places = frac.padEnd(min, "0");
  return places ? `${whole}.${places}` : whole;
}

function Status({ inv, voided }: { inv: InvoiceData; voided?: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  if (voided) return <Badge size="lg" variant="light" color="bad">{t("invoice.voided")}</Badge>;
  if (inv.status === "paid") {
    return (
      <span className="inv-paid" role="status">
        <IconCircleCheck size={20} stroke={2} aria-hidden />
        <span>
          <b>{t("invoice.paid_badge")}</b>
          {inv.paid?.on && <small>{t("invoice.paid_on", { day: formatDay(inv.paid.on, lang) })}</small>}
        </span>
      </span>
    );
  }
  const map = { running: ["warn", "invoice.running"], loss: ["bad", "invoice.loss"], open: ["warn", "invoice.open_badge"] } as const;
  const [color, key] = map[inv.status];
  return (
    <span className="inv-state">
      <Badge size="lg" variant="light" color={color}>{t(key)}</Badge>
      {inv.due_on && inv.days_left !== undefined && inv.status !== "loss" && <small>{dueText(t, lang, inv.due_on, inv.days_left)}</small>}
    </span>
  );
}

/** What the PDF holds, on screen: each figure once; the owner's note and pictures under the figures. */
function Body({ inv, voided, notes }: { inv: InvoiceData; voided?: boolean; notes?: ReactNode }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const scheme = useScheme();
  const money = (v: string | number) => formatMoney(String(v), lang);
  const minus = (v: string) => (n(v) === 0 ? money(v) : money(String(-n(v))));
  // The local currency to its own places; when it is the dollar the dollar figure says it already.
  const usdOnly = localIsUsd();
  const local = (v: string | null) => (v === null ? "—" : t("electricity.rings.local", { value: formatNumber(v, lang, localDecimals()) }));
  const lrate = (v: string | null | undefined) => rateText(v, Math.max(localDecimals(), 2));
  const pct = (v: string | null) => (v === null ? "—" : `${formatNumber(v, lang, 1)}%`);
  const days = (v: string) => t("invoice.days_v", { d: formatNumber(v, lang, 1) });
  // An ASIC only mines: nothing about renting shows on its side (the owner, round 5).
  const asic = inv.kind === "asic";
  // The same amount in the local currency, after a label: «صافي الربح (9.274 د.ب)».
  const inLocal = (v: string | null | undefined) => (v && !usdOnly ? ` (${local(v)})` : "");
  const kwh = (v: string) => `${formatNumber(v, lang, 1)} ${kwhUnit(lang)}`;
  const { money: m, electricity: power, work, recovery: rec } = inv;
  const others = Math.max(n(power.project_kwh) - n(power.kwh), 0);
  const priced = inv.projects.find((p) => p.price.source !== "tariff");
  const tariff = priced?.price.local_per_kwh ?? power.tariff_local_per_kwh;
  const sources = [...new Set(inv.projects.map((p) => p.price.source))];
  const occupancy = work.rental_pct === null ? null : String(n(work.rental_pct) + n(work.mining_pct));
  const left = rec.days_left;

  const bill = n(m.bill_usd);
  const payments = inv.payments ?? [];
  const statement: { label: string; value: string; strong?: boolean; tone?: "muted" | "good"; note?: string }[] = [
    ...(asic ? [] : [{ label: t("invoice.rental"), value: money(m.rental_usd) }]),
    { label: t("invoice.mining"), value: money(m.mining_usd) },
    { label: t("invoice.revenue"), value: money(m.revenue_usd), strong: true },
    { label: `${t("invoice.fees")}${inLocal(m.fixed_fee_local)}`, value: minus(m.fees_usd), tone: "muted" },
    { label: `${t("invoice.electricity")}${usdOnly ? "" : ` (${local(bill ? m.panel_electricity_local ?? null : m.electricity_local)})`}`, value: minus(m.electricity_usd), tone: "muted" },
    // their part of a real bill's difference: a credit when the bill came in under the panel's figure
    ...(bill ? [{ label: t("invoice.bill"), value: minus(m.bill_usd!), tone: bill < 0 ? "good" as const : "muted" as const }] : []),
    { label: t("invoice.expenses"), value: minus(m.expenses_usd), tone: "muted" },
    { label: `${t("invoice.net")}${inLocal(m.net_local)}`, value: money(m.net_usd), strong: true },
    ...m.adjustments.map((a) => ({
      label: a.type === "price_diff" ? t("invoice.price_diff") : t(`duesPage.line_${a.type}`, { month: monthName(a.month, lang) }),
      value: money(a.amount_usd),
    })),
  ];
  if (m.adjustments.length > 0) statement.push({ label: `${t("invoice.total")}${inLocal(m.total_local)}`, value: money(m.total_usd), strong: true });
  const parts = payments.filter((x) => !x.closes);
  for (const x of parts) {
    statement.push({ label: t(x.early ? "duesPage.pay_early" : "duesPage.pay_part", { day: formatDay(x.on, lang) }), value: money(x.amount_usd), tone: "good",
      note: x.notes ? t("duesPage.reason", { reason: x.notes }) : undefined });
  }
  if (n(inv.other_paid_usd) !== 0) statement.push({ label: t("invoice.other_paid"), value: money(inv.other_paid_usd!), tone: "good" });
  const close = payments.find((x) => x.closes);
  if (inv.paid && close && parts.length > 0) statement.push({ label: t("duesPage.pay_rest", { day: formatDay(close.on, lang) }), value: money(close.amount_usd), tone: "good" });
  else if (inv.paid) statement.push({ label: `${t("invoice.paid_line", { day: inv.paid.on ? formatDay(inv.paid.on, lang) : monthName(inv.month, lang) })}${inLocal(inv.paid.local)}`, value: money(inv.paid.usd), tone: "good" });
  if (inv.paid && inv.moved) {
    // changed after it was paid: settled on a later month's due
    statement.push({ label: t(n(inv.moved.usd) < 0 ? "invoice.moved_off" : "invoice.moved_on", { month: inv.moved.month_name[lang] }), value: money(inv.moved.usd), tone: "muted" });
  }
  if (!inv.paid && inv.open_usd != null) statement.push({ label: `${t("invoice.open_left", { day: inv.due_on ? formatDay(inv.due_on, lang) : "" })}${inLocal(inv.open_local)}`, value: money(inv.open_usd), strong: true });

  return (
    <div className="inv">
      <header className="inv-head">
        <div className="inv-head-main">
          <span className="inv-head-kicker">{t("invoice.doc_title")}</span>
          <h3>{inv.partner.name}</h3>
          <span>{monthName(inv.month, lang)}</span>
        </div>
        <dl className="inv-head-meta">
          <div><dt>{t("invoice.number")}</dt><dd className="gp-num" dir="ltr">{inv.number ?? t("invoice.draft_no")}</dd></div>
          <div><dt>{t("invoice.issued")}</dt><dd className="gp-num" dir="ltr">{inv.issued_on}</dd></div>
          <div><dt>{t("invoice.period")}</dt><dd className="gp-num" dir="ltr">{inv.from} → {inv.to}</dd></div>
        </dl>
        <Status inv={inv} voided={voided} />
      </header>

      <section className="gp-panel inv-figures" aria-label={t("invoice.statement")}>
        <FigureTile tone="hero" label={t("invoice.k_net")} value={money(m.net_usd)} negative={isLoss(m.net_usd)} sub={m.net_local && !usdOnly ? local(m.net_local) : undefined} />
        <FigureTile label={t("invoice.k_days")} value={formatNumber(work.worked_days, lang, 1)} sub={t("invoice.k_days_sub", { n: formatNumber(work.elapsed_days, lang, 1) })} />
        <FigureTile label={t(asic ? "invoice.occupancy_asic" : "invoice.occupancy")} value={pct(occupancy)} />
        <FigureTile label={t("invoice.k_power")} value={usdOnly ? money(power.cost_usd) : local(power.cost_local)} sub={kwh(power.kwh)} />
      </section>
      {notes}

      <div className="inv-grid">
        <section className="gp-ringcard" aria-label={t("invoice.statement")}>
          <h3 className="gp-ringcard-title">{t("invoice.statement")}</h3>
          <dl className="inv-statement">
            {statement.map((r, i) => (
              <div key={i} data-strong={r.strong || undefined} data-tone={r.tone}>
                <dt>{r.label}{r.note && <small className="inv-reason">{r.note}</small>}</dt>
                <dd className="gp-num" dir="ltr" data-negative={(r.tone !== "muted" && r.value.includes("-")) || undefined}>{r.value}</dd>
              </div>
            ))}
          </dl>
        </section>

        <RingCard title={t(asic ? "invoice.work_asic" : "invoice.work")} centre={{ value: pct(occupancy), label: t(asic ? "invoice.occupancy_asic" : "invoice.occupancy") }} rows={[
          ...(asic ? [] : [{ key: "rental", value: n(work.rental_days), fill: seriesColor(0, scheme), label: t("invoice.w_rental"), display: days(work.rental_days), sub: <>{pct(work.rental_pct)} · <span dir="ltr">{money(m.rental_usd)}</span></> }]),
          { key: "mining", value: n(work.mining_days), fill: seriesColor(2, scheme), label: t("invoice.w_mining"), display: days(work.mining_days), sub: <>{pct(work.mining_pct)} · <span dir="ltr">{money(m.mining_usd)}</span></> },
          { key: "idle", value: n(work.idle_days), fill: seriesColor(OTHER, scheme), label: t("invoice.w_idle"), display: days(work.idle_days), sub: pct(work.idle_pct) },
        ]}>
          <Facts rows={[{ label: t("invoice.active"), value: t("invoice.active_v", { n: work.active_days, t: inv.days }) }]} />
        </RingCard>

        <RingCard title={t("invoice.power")} centre={{ value: formatNumber(power.kwh, lang, 1), label: kwhUnit(lang) }} rows={[
          { key: "mine", value: n(power.kwh), fill: seriesColor(6, scheme), label: t("invoice.yours"), display: kwh(power.kwh) },
          { key: "others", value: others, fill: seriesColor(OTHER, scheme), label: t("invoice.others"), display: kwh(String(others)) },
        ]}>
          <Facts rows={[
            { label: `${t("invoice.tariff")} · ${sources.length > 1 ? t("pay.pd_src_mixed") : t(`pay.pd_src_${sources[0] ?? "tariff"}`)}`,
              // The sub-unit (fils, halala, cents) beside it, where the install's currency has one.
              value: tariff ? <>{t("pay.pd_tariff_value", { value: lrate(tariff) })}{hasSubunit() && <> <span className="gp-hint">({t("pay.pd_fils", { value: formatNumber(n(tariff) * (subunitFactor() ?? 1), lang, 1) })})</span></>}</> : "—" },
            { label: t("invoice.effective"), value: power.effective_local_per_kwh ? t("pay.pd_tariff_value", { value: lrate(power.effective_local_per_kwh) }) : "—" },
            ...(usdOnly ? [] : [{ label: t("invoice.rate"), value: power.local_usd ? t("invoice.rate_v", { v: rateText(power.local_usd) }) : "—" }]),
            ...(inv.bills ?? []).flatMap((b) => [
              { label: t("invoice.bill_fact", { a: b.from, b: b.to }), value: <span dir="ltr">{money(b.bill_usd)} <span className="gp-hint">({t("invoice.bill_panel", { p: money(b.panel_usd) })})</span></span> },
              { label: t("invoice.bill_share"), value: <span dir="ltr" className={n(b.gap_usd) < 0 ? "inv-good" : undefined}>{minus(b.gap_usd)}</span> },
            ]),
            { label: t("invoice.cost"), value: usdOnly ? money(power.cost_usd) : local(power.cost_local), strong: true },
          ]} />
        </RingCard>

        <RingCard title={t("invoice.capital")} centre={{ value: pct(rec.recovered_pct), label: t("invoice.recovered_pct") }} rows={[
          { key: "back", value: Math.min(Math.max(n(rec.recovered), 0), n(rec.capital)), fill: seriesColor(2, scheme), label: t("invoice.recovered"), display: money(String(Math.max(n(rec.recovered), 0))) },
          { key: "left", value: n(rec.remaining), fill: seriesColor(OTHER, scheme), label: t("invoice.remaining"), display: money(rec.remaining) },
        ]}>
          <Facts rows={[
            { label: t("invoice.put_in"), value: <span dir="ltr">{money(rec.capital)}</span> },
            { label: t("invoice.avg", { n: rec.recent_days }), value: <span dir="ltr">{money(rec.avg_daily)}</span> },
            { label: t("invoice.days_left"), value: left === 0 ? t("invoice.done") : left === null ? t("invoice.unknown") : t("invoice.days_left_v", { n: left }), strong: true },
          ]} />
        </RingCard>
      </div>

      {/* Every partner sees their projects, one or more (the owner, 2026-12-13): what each earned and burned. */}
      {inv.projects.length > 0 && (
        <section className="inv-projects" aria-label={t("invoice.by_project")}>
          <h3 className="gp-ringcard-title">{t("invoice.by_project")}</h3>
          <Table.ScrollContainer minWidth={720}>
            <Table verticalSpacing={6} className="gp-compact" aria-label={t("pay.project")}>
              <Table.Thead><Table.Tr>
                <Table.Th>{t("pay.project")}</Table.Th><Table.Th>{t("pay.share")}</Table.Th>
                {!asic && <Table.Th>{t("invoice.rental")}</Table.Th>}<Table.Th>{t("invoice.mining")}</Table.Th>
                <Table.Th>{t("pay.col_kwh")}</Table.Th><Table.Th>{t("pay.col_tariff")}</Table.Th><Table.Th>{t("invoice.c_power")}</Table.Th>
                <Table.Th>{t("pay.col_days")}</Table.Th><Table.Th>{t("invoice.net")}</Table.Th>
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {inv.projects.map((p) => (
                  <Table.Tr key={p.id}>
                    <Table.Td fw={600}>{p.name}</Table.Td>
                    <Table.Td className="gp-num">{pct(p.percent)}</Table.Td>
                    {!asic && <Table.Td className="gp-num" dir="ltr">{p.rental_usd !== undefined ? money(p.rental_usd) : "—"}
                      <small className="inv-sub">{pct(p.rental_pct)}</small></Table.Td>}
                    <Table.Td className="gp-num" dir="ltr">{p.mining_usd !== undefined ? money(p.mining_usd) : "—"}
                      <small className="inv-sub">{pct(p.mining_pct)}</small></Table.Td>
                    <Table.Td className="gp-num">{formatNumber(p.kwh, lang, 1)}</Table.Td>
                    <Table.Td className="gp-num">{lrate(p.price.local_per_kwh)}</Table.Td>
                    <Table.Td className="gp-num">{local(p.electricity_local)}</Table.Td>
                    <Table.Td className="gp-num">{formatNumber(p.worked_days, lang, 1)}</Table.Td>
                    <Table.Td className="gp-num" c={isLoss(p.net) ? "bad" : undefined} dir="ltr">{money(p.net)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </section>
      )}

      {inv.expenses.length > 0 && (
        <section className="inv-expenses" aria-label={t("invoice.expenses_title")}>
          <h3 className="gp-ringcard-title">{t("invoice.expenses_title")}</h3>
          <Facts rows={inv.expenses.map((x) => ({ label: `${formatDay(x.day, lang)} · ${x.description}`, value: <span dir="ltr">{money(x.amount_usd)}</span> }))} />
          <p className="gp-hint">{t("invoice.expenses_note")}</p>
        </section>
      )}
      <p className="gp-hint gp-note">{t(asic ? "invoice.note_asic" : "invoice.note")}</p>
    </div>
  );
}

/** The partner's saved invoices, newest first: live until their month is paid, then final; a voided one is struck through. */
function SavedList({ list, current, onOpen }: { list: SavedInvoice[]; current: number | null; onOpen: (id: number) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  if (list.length === 0) return null;
  return (
    <section className="inv-saved" aria-label={t("invoice.saved_title")}>
      <h3 className="gp-ringcard-title">{t("invoice.saved_title")}</h3>
      <ul>
        {list.map((x) => (
          <li key={x.id} data-current={x.id === current || undefined} data-voided={x.voided_at ? "" : undefined}>
            <Anchor component="button" type="button" onClick={() => onOpen(x.id)} className="gp-num" dir="ltr">{x.number}</Anchor>
            <span className="gp-num" dir="ltr">{x.from} → {x.to}</span>
            <b className="gp-num" dir="ltr">{formatMoney(x.total_usd, lang)}</b>
            <span className="gp-hint">{x.voided_at ? t("invoice.voided") : x.live ? t("invoice.saved_live") : x.automatic ? t("invoice.saved_auto") : t("invoice.saved_by_hand")}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A partner's invoice: a saved one (with its PDF), or a new one for any dates — from a 1st to the
 *  next 1st by default — that can be saved with the partner. Until its month is paid an invoice
 *  follows the books: it is read again every minute and says when it was last brought up to date. */
export function InvoiceModal({ target, onClose }: { target: InvoiceTarget | null; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { section } = useSection();
  const manage = useAuth().can("manage_partners");
  const qc = useQueryClient();
  const pid = target?.partnerId;
  const [chosen, setChosen] = useState<number | "new" | null>(null);
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [voiding, setVoiding] = useState<string | null>(null);
  const [noting, setNoting] = useState(false);
  const [viewing, setViewing] = useState(false);

  const list = useQuery({ queryKey: ["invoices", section, pid], queryFn: () => partnersApi.invoices(section, pid!), enabled: pid !== undefined, refetchInterval: LIVE_MS });
  const period = useQuery({ queryKey: ["invoices", "period", target?.month], queryFn: () => partnersApi.invoicePeriod(target!.month), enabled: target !== null });
  useEffect(() => { setChosen(null); setVoiding(null); setNoting(false); setViewing(false); setFrom(""); setTo(""); }, [target]);
  // Filled once, from the month: clearing a field to type a new date must not bring the default back.
  useEffect(() => { if (period.data && !from && !to) { setFrom(period.data.from); setTo(period.data.to); } }, [period.data, from, to]);

  // Opens on the month's saved invoice when there is one; otherwise on a new one.
  const ofMonth = list.data?.find((x) => x.month === target?.month && !x.voided_at);
  const shown = chosen ?? (list.data ? ofMonth?.id ?? "new" : null);
  const saved = useQuery({
    queryKey: ["invoices", "one", shown], queryFn: () => partnersApi.savedInvoice(shown as number), enabled: typeof shown === "number",
    refetchInterval: (q) => (q.state.data?.voided_at ? false : LIVE_MS),
  });
  const ready = shown === "new" && !!from && !!to && to > from;
  const preview = useQuery({
    queryKey: ["invoices", "preview", section, pid, from, to], enabled: ready && pid !== undefined,
    queryFn: () => partnersApi.invoicePreview(section, pid!, from, to), placeholderData: (prev) => prev, refetchInterval: LIVE_MS,
  });
  const save = useMutation({
    mutationFn: () => partnersApi.saveInvoice({ kind: section, partner_id: pid!, from, to }),
    onSuccess: (row) => { void qc.invalidateQueries({ queryKey: ["invoices"] }); setChosen(row.id); },
  });
  const voidIt = useMutation({
    mutationFn: () => partnersApi.voidInvoice(shown as number, voiding!),
    onSuccess: () => { void qc.invalidateQueries({ queryKey: ["invoices"] }); setVoiding(null); },
  });
  const current = typeof shown === "number" ? list.data?.find((x) => x.id === shown) : undefined;
  const data = shown === "new" ? preview.data : saved.data?.data;
  const error = list.error ?? period.error ?? saved.error ?? preview.error ?? save.error ?? voidIt.error;
  const other: Language = lang === "ar" ? "en" : "ar";
  // The note goes with the partner's month (the invoice's own), so the draft and the saved one share it.
  const noteKey = data ? { kind: data.kind ?? section, partnerId: data.partner.id, month: data.month } : null;
  const attach = manage && noteKey && !current?.voided_at ? (
    <Button variant="light" leftSection={<IconPaperclip size={16} />} className="inv-attach" onClick={() => setNoting(true)}>{t("inv_notes.attach")}</Button>
  ) : null;

  return (
    <Modal opened={target !== null} onClose={onClose} size={980} centered closeOnEscape={!viewing}
      title={target ? t("invoice.title", { name: target.name, month: monthName(target.month, lang) }) : ""}>
      {target?.justPaid && <Alert color="good" variant="light" mb="sm" icon={<IconCircleCheck size={18} />}>{t("invoice.after_pay")}</Alert>}
      <ErrorAlert error={error} mb="sm" />

      {shown === "new" && (
        <Group align="flex-end" gap="sm" mb="md" className="inv-dates">
          <TextInput type="date" label={t("invoice.from")} value={from} dir="ltr" onChange={(e) => setFrom(e.currentTarget.value)} />
          <TextInput type="date" label={t("invoice.to")} description={t("invoice.to_hint")} value={to} dir="ltr" onChange={(e) => setTo(e.currentTarget.value)} />
          {period.data && (from !== period.data.from || to !== period.data.to) && (
            <Button variant="subtle" size="sm" onClick={() => { setFrom(period.data!.from); setTo(period.data!.to); }}>{t("invoice.whole_month")}</Button>
          )}
          {manage && <Button loading={save.isPending} disabled={!ready || !preview.data} onClick={() => save.mutate()}>{t("invoice.save")}</Button>}
          {attach}
        </Group>
      )}
      {shown === "new" && from && to && to <= from && <Text c="bad" size="sm" mb="sm">{t("invoice.bad_dates")}</Text>}

      {typeof shown === "number" && attach && <Group justify="flex-end" mb="xs">{attach}</Group>}
      {(list.isPending || (shown === "new" ? preview.isPending && ready : saved.isPending)) && <Loader size="sm" />}
      {data && !current?.voided_at && (
        <p className="inv-live" data-final={data.final || undefined}>
          {data.final ? <IconCircleCheck size={15} aria-hidden /> : <IconRefresh size={15} aria-hidden />}
          {t(data.final ? "invoice.final" : "invoice.live", { time: new Date(data.updated_at ?? (shown === "new" ? preview.dataUpdatedAt : saved.dataUpdatedAt)).toLocaleTimeString(locale(lang), { hour: "2-digit", minute: "2-digit", timeZone: panelZone() }) })}
        </p>
      )}
      {data && <Body inv={data} voided={!!current?.voided_at}
        notes={noteKey && <InvoiceNotes noteKey={noteKey} editing={noting} onEditing={setNoting} onViewing={setViewing} />} />}

      <Group justify="space-between" gap="sm" mt="md" className="inv-actions">
        <Group gap="xs">
          {typeof shown === "number" && (
            <Button variant="default" size="sm" onClick={() => setChosen("new")}>{t("invoice.new_dates")}</Button>
          )}
          {manage && current && !current.voided_at && (voiding === null
            ? <Button variant="subtle" color="bad" size="sm" onClick={() => setVoiding("")}>{t("invoice.void")}</Button>
            : <Group gap="xs" align="flex-end">
                <TextInput size="sm" label={t("common.reason")} value={voiding} onChange={(e) => setVoiding(e.currentTarget.value)} maxLength={500} />
                <Button size="sm" color="bad" disabled={!voiding.trim()} loading={voidIt.isPending} onClick={() => voidIt.mutate()}>{t("invoice.void")}</Button>
              </Group>)}
        </Group>
        {typeof shown === "number" && current && !current.voided_at && (
          <Group gap="sm">
            <Button component="a" variant="subtle" size="sm" download href={partnersApi.invoicePdfUrl(shown, other)}>{t("invoice.download_en")}</Button>
            <Button component="a" leftSection={<IconDownload size={16} />} download href={partnersApi.invoicePdfUrl(shown, lang)}>{t("invoice.download")}</Button>
          </Group>
        )}
        {shown === "new" && <Text size="xs" c="dimmed">{t("invoice.save_first")}</Text>}
      </Group>

      <SavedList list={list.data ?? []} current={typeof shown === "number" ? shown : null} onOpen={(id) => { setChosen(id); setVoiding(null); }} />
    </Modal>
  );
}
