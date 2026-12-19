import { Button, Skeleton, Table } from "@mantine/core";
import { IconCalendarStats, IconFileInvoice } from "@tabler/icons-react";
import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { partnersApi, sumDecimals, type Statement } from "../../api/partners";
import { BillGapPart } from "../../components/BillGapPart";
import { EstimatePart } from "../../components/EstimateTag";
import { InvoiceModal, type InvoiceTarget } from "../../components/InvoiceModal";
import { PartnerName } from "../../components/PartnerCard";
import { Panel } from "../../components/ui/Panel";
import { RangePicker } from "../../components/ui/RangePicker";
import type { Language } from "../../i18n";
import { formatCost, formatMoney, isLoss, monthName } from "../../lib/format";
import type { Section } from "../../section";
import { electricityPaying, monthPaying, PayForm, type Paying } from "./PayForm";
import { keys, n, percentText, REFRESH_MS, sameSide, shows } from "./shared";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

/** The partners page's presets, «هذا الشهر» first: it starts again on the 1st. */
export const PERIODS = ["this_month", "previous_month", "all"] as const;
export type Period = (typeof PERIODS)[number];

/** A number in a table cell: tabular digits, isolated left-to-right inside the Arabic text. */
const Num = ({ children, loss }: { children: ReactNode; loss?: boolean }) =>
  <span className={loss ? "gp-num ov-loss" : "gp-num"}>{children}</span>;

/** One ended month still open for a partner (the old dues page's line). */
interface OpenMonth { month: string; open: string; dueOn: string; daysLeft: number }

/** Each partner's share of all the side's capital: their percent of each project weighted by its
 *  capital (one project: its percent exactly). Display only. */
function shareOf(id: number, projects: Statement["projects"]): number | null {
  const total = projects.reduce((s, p) => s + n(p.capital_usd), 0);
  if (!(total > 0)) return null;
  const mine = projects.reduce((s, p) => s + (n(p.partners.find((x) => x.id === id)?.percent) / 100) * n(p.capital_usd), 0);
  return (mine / total) * 100;
}

/** «الشركاء»: one table for the chosen period: each partner's share, income, electricity, net, what
 *  was paid and what is owed, then the electricity still to pay and the totals. The months that
 *  ended and are still open show on the partner's row with «دفع» and «الفاتورة»; «سجل الأشهر» opens
 *  every month. Price differences stay inside «المستحق». What belongs to no partner (`unassigned`, the
 *  overview's) has a line of its own, so the total net is the side's, as on the cards above. */
export function Partners({ section, manage, unassigned, onMonths }: {
  section: Section; manage: boolean; unassigned?: Partial<Record<Period, string>>; onMonths: () => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [period, setPeriod] = useState<Period>("this_month");
  const [paying, setPaying] = useState<Paying | null>(null);
  const [invoice, setInvoice] = useState<InvoiceTarget | null>(null);
  const params = `preset=${period}`;
  const q = useQuery({
    queryKey: keys.statement(section, params), queryFn: () => partnersApi.statement(section, params),
    refetchInterval: REFRESH_MS, placeholderData: sameSide(section),
  });
  const dues = useQuery({ queryKey: keys.dues(section), queryFn: () => partnersApi.monthlyDues(section), refetchInterval: REFRESH_MS });

  const data = q.data;
  const money = (v: string | number) => formatMoney(String(v), lang);
  const cost = (v: string | number) => (n(v) === 0 ? money(v) : `− ${formatCost(String(v), lang)}`);
  const month = data?.month;
  // The side's own columns, when the server gives them (the hero's figures to the cent); the total row
  // shows them, with what belongs to no partner and the coin price change as lines of their own over
  // it, so each column adds up and income − fees − electricity − expenses = net reads right.
  const side = data?.side;
  const moved = data?.price_diff;
  const anyOf = (key: "fees" | "expenses") => !!data && [data.totals[key], side?.[key], data.unassigned?.[key]].some(shows);
  const hasFees = anyOf("fees");
  const hasExpenses = anyOf("expenses");
  // On a month the server's paid / owed are already that month's (its all-time ones are all_paid /
  // all_owed), so the row and the totals read them as they come.
  const paidOf = (p: Statement["partners"][number]) => p.paid;
  const paidTotal = data ? data.totals.paid : "0";

  // Ended months still open, oldest first, by partner.
  const open = new Map<number, OpenMonth[]>();
  for (const m of [...(dues.data?.months ?? [])].reverse()) {
    if (m.running) continue;
    for (const p of m.partners) {
      if (p.status !== "open" || !shows(p.open_usd)) continue;
      open.set(p.id, [...(open.get(p.id) ?? []), { month: m.month, open: p.open_usd, dueOn: m.due_on, daysLeft: m.days_left }]);
    }
  }
  const hasOpen = open.size > 0;
  const projectsPower = data?.electricity.length ?? 0;
  const power = (data?.electricity ?? []).filter((e) => shows(e.due_usd)); // a paid one needs no line
  // Not while the last period's figures still stand in for the chosen one's. The statement's own line
  // wins; the overview's net alone stands in for a server without it.
  const nobodyCols = data?.unassigned && Object.values(data.unassigned).some(shows) ? data.unassigned : null;
  const nobody = data?.unassigned ? nobodyCols?.net : q.isPlaceholderData ? undefined : unassigned?.[period];
  const showNobody = !!nobodyCols || shows(nobody);
  const totals = side ?? data?.totals;
  const totalNet = data && (side ? side.net : shows(nobody) ? sumDecimals([data.totals.net, nobody!]) : data.totals.net);
  const adjust = month?.adjustments;
  const adjustments = adjust ? (["fee", "late", "loss"] as const).filter((k) => shows(adjust[k])) : [];
  const columns = 7 + (hasFees ? 1 : 0) + (hasExpenses ? 1 : 0);

  const options = PERIODS.map((p) => ({ value: p, label: t(`overviewPage.partners.p_${p}`) }));
  const actions = (
    <>
      <RangePicker value={period} onChange={setPeriod} options={options} label={t("overviewPage.partners.period")} />
      <Button size="xs" variant="default" leftSection={<IconCalendarStats size={15} aria-hidden />} onClick={onMonths}>
        {t("overviewPage.partners.months")}
      </Button>
    </>
  );

  const payMonth = (id: number, name: string, o: OpenMonth) => setPaying(monthPaying(t, lang, {
    section, partnerId: id, name, month: o.month, running: false, dueOn: o.dueOn, daysLeft: o.daysLeft, open: o.open,
    onDone: () => setInvoice({ partnerId: id, name, month: o.month, justPaid: true }),
  }));

  return (
    <Panel className="ov-partners" title={t("overviewPage.partners.title")} actions={actions}>
      <ErrorAlert error={q.error} />
      {q.isPending && <Skeleton height={160} radius="md" />}
      {data && data.partners.length === 0 && <p className="gp-hint ov-empty">{t("overviewPage.partners.empty")}</p>}
      {data && data.partners.length > 0 && (
        <>
          <Table.ScrollContainer minWidth={hasOpen ? 900 : 680}>
            <Table verticalSpacing="sm" className="gp-compact ov-table" aria-label={t("overviewPage.partners.title")}
              aria-busy={q.isPlaceholderData || undefined} data-stale={q.isPlaceholderData || undefined}>
              <Table.Thead><Table.Tr>
                <Table.Th className="ov-c-name">{t("overviewPage.partners.col_partner")}</Table.Th>
                <Table.Th title={t("overviewPage.partners.share_hint")}>{t("overviewPage.partners.col_share")}</Table.Th>
                <Table.Th>{t("overviewPage.partners.col_revenue")}</Table.Th>
                {hasFees && <Table.Th>{t("overviewPage.partners.col_fees")}</Table.Th>}
                <Table.Th>{t("overviewPage.partners.col_electricity")}</Table.Th>
                {hasExpenses && <Table.Th>{t("overviewPage.partners.col_expenses")}</Table.Th>}
                <Table.Th>{t("overviewPage.partners.col_net")}</Table.Th>
                <Table.Th>{t("overviewPage.partners.col_paid")}</Table.Th>
                <Table.Th>{t("overviewPage.partners.col_owed")}</Table.Th>
                {hasOpen && <Table.Th className="ov-c-open">{t("overviewPage.partners.col_open")}</Table.Th>}
              </Table.Tr></Table.Thead>
              <Table.Tbody>
                {data.partners.map((p) => {
                  const share = shareOf(p.id, data.projects);
                  return (
                    <Table.Tr key={p.id}>
                      <Table.Td className="ov-c-name"><PartnerName id={p.id} name={p.name} /></Table.Td>
                      <Table.Td><Num>{share === null ? "—" : percentText(share)}</Num></Table.Td>
                      <Table.Td><Num>{money(p.revenue)}</Num><EstimatePart usd={p.estimated} /></Table.Td>
                      {hasFees && <Table.Td><Num>{cost(p.fees)}</Num></Table.Td>}
                      <Table.Td><Num>{cost(p.electricity)}</Num><BillGapPart usd={p.electricity_bill} /></Table.Td>
                      {hasExpenses && <Table.Td><Num>{cost(p.expenses)}</Num></Table.Td>}
                      <Table.Td className="ov-c-net"><Num loss={isLoss(p.net)}>{money(p.net)}</Num><EstimatePart usd={p.estimated} /><BillGapPart usd={p.electricity_bill} /></Table.Td>
                      <Table.Td><Num>{money(paidOf(p))}</Num></Table.Td>
                      <Table.Td className="ov-c-owed">
                        <Num loss={isLoss(p.owed)}>{money(p.owed)}</Num>
                        {!month && <><EstimatePart usd={p.estimated_owed} /><BillGapPart usd={p.electricity_bill_owed} /></>}
                      </Table.Td>
                      {hasOpen && (
                        <Table.Td className="ov-c-open">
                          <ul className="ov-open" aria-label={t("overviewPage.partners.open_of", { name: p.name })}>
                            {(open.get(p.id) ?? []).map((o) => (
                              <li key={o.month}>
                                <span className="ov-open-badge">{monthName(o.month, lang)} <b className="gp-num" dir="ltr">{money(o.open)}</b></span>
                                {manage && (
                                  <Button size="compact-sm" aria-label={t("duesPage.pay_title", { name: p.name, month: monthName(o.month, lang) })}
                                    onClick={() => payMonth(p.id, p.name, o)}>{t("overviewPage.partners.pay")}</Button>
                                )}
                                <Button size="compact-sm" variant="subtle" leftSection={<IconFileInvoice size={14} aria-hidden />}
                                  aria-label={t("invoice.button_of", { name: p.name, month: monthName(o.month, lang) })}
                                  onClick={() => setInvoice({ partnerId: p.id, name: p.name, month: o.month })}>{t("invoice.button")}</Button>
                              </li>
                            ))}
                          </ul>
                        </Table.Td>
                      )}
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
              <Table.Tfoot>
                {power.map((e) => (
                  <Table.Tr key={e.project_id} className="ov-power-row">
                    <Table.Td colSpan={columns - 1} className="ov-c-name">
                      {projectsPower > 1 ? t("overviewPage.partners.power_left_of", { project: e.project }) : t("overviewPage.partners.power_left")}
                    </Table.Td>
                    <Table.Td className="ov-c-owed">
                      <span className="ov-power-due">
                        <Num>{formatCost(e.due_usd, lang)}</Num>
                        {manage && (
                          <Button size="compact-sm" variant="default"
                            aria-label={t("pay.electricity_pay_title", { name: e.project })}
                            onClick={() => setPaying(electricityPaying(t, { projectId: e.project_id, project: e.project, due: e.due_usd }))}>
                            {t("overviewPage.partners.pay")}
                          </Button>
                        )}
                      </span>
                    </Table.Td>
                    {hasOpen && <Table.Td />}
                  </Table.Tr>
                ))}
                {showNobody && (nobodyCols ? (
                  <Table.Tr className="ov-power-row ov-side-row">
                    <Table.Td colSpan={2} className="ov-c-name">{t("overviewPage.partners.unassigned")}</Table.Td>
                    <Table.Td><Num>{money(nobodyCols.revenue)}</Num></Table.Td>
                    {hasFees && <Table.Td><Num>{cost(nobodyCols.fees)}</Num></Table.Td>}
                    <Table.Td><Num>{cost(nobodyCols.electricity)}</Num></Table.Td>
                    {hasExpenses && <Table.Td><Num>{cost(nobodyCols.expenses)}</Num></Table.Td>}
                    <Table.Td className="ov-c-net"><Num loss={isLoss(nobodyCols.net)}>{money(nobodyCols.net)}</Num></Table.Td>
                    <Table.Td colSpan={hasOpen ? 3 : 2} />
                  </Table.Tr>
                ) : (
                  <Table.Tr className="ov-power-row">
                    <Table.Td colSpan={columns - 3} className="ov-c-name">{t("overviewPage.partners.unassigned")}</Table.Td>
                    <Table.Td className="ov-c-net"><Num loss={isLoss(nobody)}>{money(nobody!)}</Num></Table.Td>
                    <Table.Td colSpan={hasOpen ? 3 : 2} />
                  </Table.Tr>
                ))}
                {side && shows(moved) && (
                  <Table.Tr className="ov-power-row ov-side-row">
                    <Table.Td colSpan={2} className="ov-c-name" title={t("overviewPage.partners.price_diff_hint")}>{t("overviewPage.partners.price_diff")}</Table.Td>
                    <Table.Td><Num loss={isLoss(moved)}>{money(moved!)}</Num></Table.Td>
                    <Table.Td colSpan={1 + (hasFees ? 1 : 0) + (hasExpenses ? 1 : 0)} />
                    <Table.Td className="ov-c-net"><Num loss={isLoss(moved)}>{money(moved!)}</Num></Table.Td>
                    <Table.Td colSpan={hasOpen ? 3 : 2} />
                  </Table.Tr>
                )}
                <Table.Tr className="ov-total-row">
                  <Table.Td colSpan={2} className="ov-c-name">{t("overviewPage.partners.total")}</Table.Td>
                  <Table.Td><Num>{money(totals!.revenue)}</Num><EstimatePart usd={data.totals.estimated} /></Table.Td>
                  {hasFees && <Table.Td><Num>{cost(totals!.fees)}</Num></Table.Td>}
                  <Table.Td><Num>{cost(totals!.electricity)}</Num><BillGapPart usd={data.totals.electricity_bill} /></Table.Td>
                  {hasExpenses && <Table.Td><Num>{cost(totals!.expenses)}</Num></Table.Td>}
                  <Table.Td className="ov-c-net"><Num loss={isLoss(totalNet)}>{money(totalNet!)}</Num></Table.Td>
                  <Table.Td><Num>{money(paidTotal)}</Num></Table.Td>
                  <Table.Td className="ov-c-owed"><Num loss={isLoss(data.totals.owed)}>{money(data.totals.owed)}</Num></Table.Td>
                  {hasOpen && <Table.Td />}
                </Table.Tr>
              </Table.Tfoot>
            </Table>
          </Table.ScrollContainer>
          {adjustments.length > 0 && (
            <p className="ov-adjust" aria-label={t("overviewPage.partners.adjust")}>
              <span className="gp-hint">{t("overviewPage.partners.adjust")}</span>
              {adjustments.map((k) => (
                <span key={k} title={t(`overviewPage.partners.adj_${k}_hint`, { defaultValue: "" }) || undefined}>{t(`overviewPage.partners.adj_${k}`)} <Num loss={isLoss(adjust![k])}>{n(adjust![k]) > 0 ? "+" : ""}{money(adjust![k])}</Num></span>
              ))}
            </p>
          )}
          <p className="gp-hint ov-note">{t(`overviewPage.partners.note_${period}`)}</p>
        </>
      )}
      <PayForm paying={paying} onClose={() => setPaying(null)} />
      <InvoiceModal target={invoice} onClose={() => setInvoice(null)} />
    </Panel>
  );
}
