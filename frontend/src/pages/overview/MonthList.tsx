import { Anchor, Button, Loader, Modal, SegmentedControl, Text } from "@mantine/core";
import { IconCalendarDue, IconCircleCheck, IconFileInvoice } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { partnersApi, type DueLine, type DueMonth, type MonthPayment } from "../../api/partners";
import { dueText, InvoiceModal, type InvoiceTarget } from "../../components/InvoiceModal";
import { PartnerName, usePartnerCard } from "../../components/PartnerCard";
import type { Language } from "../../i18n";
import { formatDay, formatMoney, isLoss, monthName } from "../../lib/format";
import type { Section } from "../../section";
import { electricityPaying, monthPaying, PayForm, type Paying } from "./PayForm";
import { keys, n, REFRESH_MS } from "./shared";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

// The old dues page in a window: each month on its own,
// newest first, with its due date and its lines; the same pay and invoice flows.

type Filter = "open" | "all";

/** Something on this month still waits to be paid: a partner's line or a project's electricity. */
const hasOpen = (m: DueMonth) => m.partners.some((p) => p.status === "open") || m.electricity.some((e) => e.status === "open");

/** Where a month stands against its due date: counting down, due, or all paid. */
function DueChip({ m }: { m: DueMonth }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const done = !m.running && !hasOpen(m);
  if (!m.due_on && !done) return null;
  const tone = done ? "good" : m.days_left <= 0 ? "warn" : m.days_left <= 3 ? "soon" : "calm";
  return (
    <span className="ov-dues-chip" data-tone={tone}>
      {done ? <IconCircleCheck size={15} aria-hidden /> : <IconCalendarDue size={15} aria-hidden />}
      {done ? t("duesPage.all_paid") : dueText(t, lang, m.due_on, m.days_left)}
    </span>
  );
}

/** A paid or settled line says so; an open one has a button instead, so nothing here for it. */
function Done({ line }: { line: Pick<DueLine, "status" | "paid_on"> }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  if (line.status === "paid") {
    return (
      <span className="ov-dues-done" role="status">
        <IconCircleCheck size={15} aria-hidden />
        {line.paid_on ? t("duesPage.status_paid_on", { day: formatDay(line.paid_on, lang) }) : t("duesPage.status_paid")}
      </span>
    );
  }
  if (line.status === "settled") return <span className="ov-dues-done" role="status"><IconCircleCheck size={15} aria-hidden />{t("duesPage.status_settled")}</span>;
  if (line.status === "loss") return <span className="ov-dues-loss" role="status">{t("duesPage.status_loss")}</span>;
  return null;
}

/** «سُحب $5.00 قبل تاريخ الاستحقاق (20 نوفمبر)», with its reason under it. */
function PaymentLine({ p }: { p: MonthPayment }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const key = p.closes ? "duesPage.pay_rest" : p.early ? "duesPage.pay_early" : "duesPage.pay_part";
  return (
    <span className="ov-dues-pay" title={p.notes ?? undefined}>
      {t(key, { day: formatDay(p.on, lang) })} <span className="gp-num" dir="ltr">{formatMoney(p.amount_usd, lang)}</span>
      {p.notes && <span className="ov-dues-reason">{t("duesPage.reason", { reason: p.notes })}</span>}
    </span>
  );
}

/** «سجل الأشهر»: every month's dues, one partner's only when `partnerId` is set (the partner card's
 *  link, `/?dues=<id>`). Each partner's line is the month's profit plus any late adjustment or loss
 *  taken off, less what was already paid of it; «دفع المستحق» pays an ended month (all or a part),
 *  «سحب مبكر» takes part of the running month before its due date. */
export function MonthList({ opened, section, manage, partnerId, onClose, onShowAll }: {
  opened: boolean; section: Section; manage: boolean; partnerId: number | null;
  onClose: () => void; onShowAll: () => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [filter, setFilter] = useState<Filter>("open");
  const [paying, setPaying] = useState<Paying | null>(null);
  const [invoice, setInvoice] = useState<InvoiceTarget | null>(null);
  // Mantine closes every open window on Escape: one over the list (a partner card, a payment, an
  // invoice) takes it for itself, so one press closes only that one.
  const card = usePartnerCard();
  const covered = card.isOpen || paying !== null || invoice !== null;
  const q = useQuery({
    queryKey: keys.dues(section), queryFn: () => partnersApi.monthlyDues(section),
    refetchInterval: REFRESH_MS, enabled: opened,
  });
  const money = (v: string | number) => formatMoney(String(v), lang);
  const data = q.data;
  const months = (data?.months ?? [])
    .map((m) => ({ ...m, partners: m.partners.filter((p) => partnerId === null || p.id === partnerId) }))
    .filter((m) => filter === "all" || m.running || hasOpen(m));
  const whose = partnerId !== null ? data?.months.flatMap((m) => m.partners).find((p) => p.id === partnerId)?.name : undefined;
  const lineText = (l: DueLine["lines"][number]) => t(`duesPage.line_${l.type}`, { month: monthName(l.month, lang) });
  const title = whose ? t("overviewPage.months.title_of", { name: whose }) : t("overviewPage.months.title");

  return (
    <>
      <Modal opened={opened} onClose={onClose} closeOnEscape={!covered} title={title} size={980} centered closeButtonProps={{ "aria-label": t("common.close") }}>
        <div className="ov-dues">
          <div className="ov-dues-top">
            <SegmentedControl size="sm" value={filter} onChange={(v) => setFilter(v as Filter)}
              data={[{ value: "open", label: t("duesPage.filter_open") }, { value: "all", label: t("duesPage.filter_all") }]}
              aria-label={t("duesPage.filter")} />
            {data && (
              <span className="gp-hint">
                {t("duesPage.open_total")} <b className="gp-num" dir="ltr">{money(data.open_usd)}</b>
              </span>
            )}
          </div>
          {partnerId !== null && (
            <p className="ov-dues-only">
              {t("duesPage.only", { name: whose ?? `#${partnerId}` })}{" "}
              <Anchor component="button" type="button" size="sm" onClick={onShowAll}>{t("duesPage.show_all")}</Anchor>
            </p>
          )}
          <ErrorAlert error={q.error} />
          {q.isPending && <Loader size="sm" />}
          {data && months.length === 0 && <Text size="sm">{t("duesPage.none_open")}</Text>}
          {months.map((m) => (
            <section key={m.month} className="ov-dues-month" data-running={m.running || undefined}
              aria-label={t("duesPage.month_title", { month: monthName(m.month, lang) })}>
              <header className="ov-dues-month-head">
                <div className="ov-dues-month-name">
                  <h3>{t("duesPage.month_title", { month: monthName(m.month, lang) })}</h3>
                  <DueChip m={m} />
                </div>
                <span className="ov-dues-month-totals">
                  <span className="gp-hint">{t(m.running ? "duesPage.total_so_far" : "duesPage.total_due")}</span>
                  <b className="gp-num" dir="ltr">{money(m.total_due_usd)}</b>
                  {!m.running && n(m.total_open_usd) > 0 && <span className="gp-hint">{t("duesPage.total_open")} <b className="gp-num" dir="ltr">{money(m.total_open_usd)}</b></span>}
                </span>
              </header>
              {m.from === null && <p className="gp-hint ov-dues-first">{t("dues.first_month_note")}</p>}
              {m.partners.length === 0 && <p className="gp-hint">{t("duesPage.no_lines")}</p>}
              <ul className="ov-dues-lines" aria-label={t("duesPage.partners_of", { month: monthName(m.month, lang) })}>
                {m.partners.map((p) => {
                  const paidSome = n(p.paid_usd) !== 0 && p.status !== "paid";
                  const payable = manage && (p.status === "open" || (m.running && n(p.open_usd) >= 0.01));
                  const paidBefore = n(p.paid_usd) - (p.payments ?? []).reduce((a, x) => a + n(x.amount_usd), 0);
                  return (
                    <li key={p.id} className="ov-dues-line" data-status={p.status}>
                      <span className="ov-dues-who"><PartnerName id={p.id} name={p.name} /></span>
                      <span className="ov-dues-parts">
                        <span>{t("duesPage.profit")} <span className="gp-num" dir="ltr">{money(p.profit_usd)}</span></span>
                        {p.lines.map((l, i) => (
                          <span key={i} className={isLoss(l.amount_usd) ? "ov-loss" : undefined}>{lineText(l)} <span className="gp-num" dir="ltr">{n(l.amount_usd) > 0 ? "+" : ""}{money(l.amount_usd)}</span></span>
                        ))}
                        {p.status !== "paid" && (p.payments ?? []).map((x, i) => <PaymentLine key={i} p={x} />)}
                        {paidSome && paidBefore >= 0.01 && (
                          <span>{t("duesPage.paid_before")} <span className="gp-num" dir="ltr">{money(paidBefore)}</span></span>
                        )}
                      </span>
                      <span className="ov-dues-due">
                        <span className="gp-hint">{t(p.status === "paid" ? "duesPage.paid_amount" : paidSome ? "duesPage.left" : m.running ? "duesPage.so_far_line" : "duesPage.due")}</span>
                        <b className={`gp-num${isLoss(p.status === "paid" ? p.due_usd : p.open_usd) ? " ov-loss" : ""}`} dir="ltr">
                          {money(p.status === "paid" ? p.due_usd : p.open_usd)}
                        </b>
                        {paidSome && <span className="gp-hint">{t("duesPage.of_due", { due: money(p.due_usd) })}</span>}
                      </span>
                      <span className="ov-dues-state">
                        <Done line={p} />
                        {payable && (
                          <Button size="xs" variant={m.running ? "light" : "filled"} onClick={() => setPaying(monthPaying(t, lang, {
                            section, partnerId: p.id, name: p.name, month: m.month, running: m.running,
                            dueOn: m.due_on, daysLeft: m.days_left, open: p.open_usd,
                            onDone: () => setInvoice({ partnerId: p.id, name: p.name, month: m.month, justPaid: true }),
                          }))}>{t(m.running ? "duesPage.pay_early_button" : "duesPage.pay_due")}</Button>
                        )}
                        <Button size="compact-sm" variant="subtle" leftSection={<IconFileInvoice size={14} />}
                          aria-label={t("invoice.button_of", { name: p.name, month: monthName(m.month, lang) })}
                          onClick={() => setInvoice({ partnerId: p.id, name: p.name, month: m.month })}>{t("invoice.button")}</Button>
                      </span>
                    </li>
                  );
                })}
              </ul>
              {partnerId === null && m.electricity.length > 0 && (
                <ul className="ov-dues-lines ov-dues-power" aria-label={t("duesPage.electricity_of", { month: monthName(m.month, lang) })}>
                  {m.electricity.map((e) => (
                    <li key={e.project_id} className="ov-dues-line" data-status={e.status}>
                      <span className="ov-dues-who">{m.electricity.length > 1 ? t("dues.electricity_of", { project: e.project }) : t("dues.electricity")}</span>
                      <span className="ov-dues-parts">
                        <span>{t(m.running ? "duesPage.power_so_far" : "dues.month_power")} <span className="gp-num" dir="ltr">{money(e.cost_usd)}</span></span>
                        {n(e.paid_usd) !== 0 && <span>{t("duesPage.paid_before")} <span className="gp-num" dir="ltr">{money(e.paid_usd)}</span></span>}
                      </span>
                      <span className="ov-dues-due"><span className="gp-hint">{t("duesPage.open")}</span> <b className="gp-num" dir="ltr">{money(e.open_usd)}</b></span>
                      <span className="ov-dues-state">
                        {e.status === "paid" && <Done line={{ status: "paid", paid_on: null }} />}
                        {manage && e.status === "open" && (
                          <Button size="xs" variant="default" onClick={() => setPaying(electricityPaying(t, {
                            projectId: e.project_id, project: e.project, due: e.open_usd, month: true,
                          }))}>{t("pay.mark_paid")}</Button>
                        )}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          ))}
        </div>
      </Modal>
      <PayForm paying={paying} onClose={() => setPaying(null)} />
      <InvoiceModal target={invoice} onClose={() => setInvoice(null)} />
    </>
  );
}
