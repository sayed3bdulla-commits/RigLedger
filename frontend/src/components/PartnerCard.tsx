import { Alert, Anchor, Button, Chip, Group, Loader, Modal, SegmentedControl, Stack, Table, Text, TextInput } from "@mantine/core";
import { useMediaQuery, useReducedMotion } from "@mantine/hooks";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis, type BarShapeProps, type TooltipContentProps } from "recharts";

import { partnerCardApi, type PartnerCardData, type PriceCurrency, type PriceMode, type PriceSource } from "../api/partnerCard";
import { AMOUNT_RE } from "../api/partners";
import { useAuth } from "../auth/AuthProvider";
import type { Language } from "../i18n";
import { errorMessage, formatDay, formatMoney, formatPrice, isLoss, kwhUnit, listText, locale, ltr, monthName, normalizeAmount, trimDecimal } from "../lib/format";
import { Segment, type Row as ChartRow } from "./ui/BarSegment";
import { useEdits } from "../edits/EditSession";
import { addDecimals, AXIS_TICK, formatNumber, n, percentText, REFRESH_MS } from "../lib/figures";
import { isLocalCode, localDecimals, localIsUsd, usdPerLocal } from "../lib/panel";
import { useSection, type Section } from "../section";
import { BillGapPart, hasBillGap } from "./BillGapPart";
import { EstimatePart, hasEstimate } from "./EstimateTag";
import { ChartFrame } from "./ui/ChartFrame";
import { PeriodSummary } from "./ui/PeriodSummary";
import { FigureTile } from "./ui/FigureTile";
import { Panel } from "./ui/Panel";
import { Ring, type RingSlice } from "./ui/Ring";
import { ErrorAlert } from "./ui/ErrorAlert";

const shows = (v: string) => Math.abs(n(v)) >= 0.005;
/** An exact stored price with all its decimals, at least `min` (trailing zeros dropped, up to 8). */
const priceDigits = (v: string, min: number) => Math.max(min, (trimDecimal(v).split(".")[1] ?? "").length);
/** A price's currency as the form's choices name it ("BHD" was the local currency's token before round 6). */
const asChoice = (c: string): PriceCurrency => (isLocalCode(c) && !localIsUsd() ? "LOCAL" : "USD");
const RING = 150;
/** The scope chip for all their projects (a project chip's value is its id). */
const ALL = "all";
const PROFIT = "var(--gp-brand)";
const LOSS = "var(--gp-bad)";

interface CardContext {
  open: (id: number, name?: string) => void;
  /** A card is showing: a window under it leaves Escape to the card. */
  isOpen: boolean;
}
const Context = createContext<CardContext | null>(null);
const NOBODY: CardContext = { open: () => {}, isOpen: false };

/** Opens any partner's card. Outside the signed-in layout (a component rendered alone) it does nothing. */
export function usePartnerCard(): CardContext {
  return useContext(Context) ?? NOBODY;
}

/** Mounted once in the signed-in layout: holds which partner's card is open and draws it. The partner
 *  stays set while the window fades out, so its content does not flash to a spinner on close. */
export function PartnerCardProvider({ children }: { children: ReactNode }) {
  const [shown, setShown] = useState<{ id: number; name?: string } | null>(null);
  const [opened, setOpened] = useState(false);
  const value = useMemo<CardContext>(() => ({
    open: (id, name) => { setShown({ id, name }); setOpened(true); },
    isOpen: opened,
  }), [opened]);
  return (
    <Context.Provider value={value}>
      {children}
      <PartnerCardModal id={shown?.id ?? null} name={shown?.name} opened={opened}
        onClose={() => setOpened(false)} onGone={() => setShown(null)} />
    </Context.Provider>
  );
}

/** A partner's name that opens their card: a quiet link in the ink colour. Where no card can open
 *  (rendered outside the layout) it is plain text. */
export function PartnerName({ id, name }: { id: number; name: string }) {
  const card = useContext(Context);
  if (!card) return <span>{name}</span>;
  return <button type="button" className="pcard-name" onClick={() => card.open(id, name)}>{name}</button>;
}

/** The card itself: centred and wide, the whole screen on a phone. Above other windows (a report's day
 *  opens it too), below the action-password gate. Titled with the name it was opened from until the
 *  card arrives, so the window always has a name. */
function PartnerCardModal({ id, name, opened, onClose, onGone }: {
  id: number | null; name?: string; opened: boolean; onClose: () => void; onGone: () => void;
}) {
  const { t } = useTranslation();
  const { section } = useSection();
  const small = useMediaQuery("(max-width: 37.5em)") ?? false;
  const q = useQuery({
    queryKey: ["partners", "card", section, id], enabled: opened && id !== null, refetchInterval: REFRESH_MS,
    queryFn: () => partnerCardApi.card(id!, section),
  });
  const data = id !== null && q.data?.id === id ? q.data : undefined;
  return (
    <Modal opened={opened} onClose={onClose} onExitTransitionEnd={onGone} centered size="xl" padding="lg" fullScreen={small} zIndex={300}
      title={data?.name ?? name ?? t("pcard.figures")} closeButtonProps={{ "aria-label": t("common.close") }}>
      <ErrorAlert error={q.error} />
      {!data && !q.error && <Loader size="sm" />}
      {data && <CardBody data={data} section={section} onLeave={onClose} />}
    </Modal>
  );
}

function CardBody({ data, section, onLeave }: { data: PartnerCardData; section: Section; onLeave: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const money = (v: string) => formatMoney(v, lang);
  const { totals } = data;
  // What the net is made of, so the line adds up: fees and expenses only when there are any.
  const netParts = [
    t("pcard.net_revenue", { value: money(totals.revenue) }),
    ...(shows(totals.fees) ? [t("pcard.net_fees", { value: money(totals.fees) })] : []),
    t("pcard.net_electricity", { value: money(totals.electricity) }),
    ...(shows(totals.expenses) ? [t("pcard.net_expenses", { value: money(totals.expenses) })] : []),
  ];
  return (
    <div className="pcard">
      <section className="gp-panel pcard-figures" aria-label={t("pcard.figures")}>
        <FigureTile tone="hero" label={t("pcard.owed")} value={money(totals.owed)} negative={isLoss(totals.owed)} sub={hasEstimate(totals.estimated_owed) || hasBillGap(totals.electricity_bill_owed) || data.open_months?.length ? <>
          <EstimatePart usd={totals.estimated_owed} /><BillGapPart usd={totals.electricity_bill_owed} />
          {!!data.open_months?.length && (
            <span className="pcard-open-months">
              {t("pcard.open_months")}{" "}
              {listText(data.open_months.map((m) => `${monthName(m.month, lang)} ${money(m.open_usd)}`), lang)}{" "}
              <Anchor component={Link} to={`/?dues=${data.id}`} size="xs" onClick={onLeave}>{t("pcard.to_dues")}</Anchor>
            </span>
          )}
        </> : undefined} />
        <FigureTile label={t("pcard.put_in")} value={money(totals.contributed)} />
        <FigureTile label={t("pcard.paid")} value={money(totals.paid)} />
        <FigureTile label={t("pcard.net")} value={money(totals.net)} negative={isLoss(totals.net)}
          sub={<>{netParts.join(" · ")}<EstimatePart usd={totals.estimated} /><BillGapPart usd={totals.electricity_bill} /></>} />
      </section>
      <div className="pcard-row">
        <RecoveryPart data={data} />
        <DailyPart data={data} />
      </div>
      <ProjectsPart data={data} />
      <ElectricityPart data={data} section={section} />
      <PaymentsPart data={data} onLeave={onLeave} />
    </div>
  );
}

/** Recovered against remaining, as the partners page's recovery cards. */
function RecoveryPart({ data }: { data: PartnerCardData }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [active, setActive] = useState<string | null>(null);
  const money = (v: string | number) => formatMoney(String(v), lang);
  const rec = data.recovery;
  const capital = n(rec.capital);
  const got = Math.min(Math.max(n(rec.recovered), 0), capital);
  const pct = rec.recovered_pct === null ? 0 : n(rec.recovered_pct);
  const parts: RingSlice[] = [
    { key: "recovered", value: got, fill: PROFIT, label: t("partner_charts.recovered"), display: money(got) },
    { key: "remaining", value: Math.max(capital - got, 0), fill: "var(--gp-grid)", label: t("partner_charts.remaining"), display: money(Math.max(capital - got, 0)) },
  ];
  return (
    <Panel title={t("partner_charts.recovery_title")}>
      {capital <= 0 ? <p className="gp-hint">{t("partner_charts.no_capital")}</p> : (
        <div className="partners-recovery-sum pcard-recovery">
          <Ring slices={parts} size={RING} thickness={16} active={active} onActive={setActive} label={t("partner_charts.recovery_title")}
            centre={{ value: `${formatNumber(pct, lang, pct % 1 === 0 ? 0 : 1)}%`, label: t("partner_charts.of_capital") }} />
          <dl>
            <dt>{t("partner_charts.recovered")}</dt><dd className="gp-num" dir="ltr">{money(rec.recovered)}</dd>
            <dt>{t("partner_charts.remaining")}</dt><dd className="gp-num" dir="ltr">{money(rec.remaining)}</dd>
            <dt>{t("partner_charts.avg_daily")}</dt><dd className="gp-num" dir="ltr">{money(rec.avg_daily)}</dd>
            <dt>{t("partner_charts.days_left")}</dt>
            <dd data-testid="pcard-days-left">{rec.days_left === null ? "—" : n(rec.remaining) === 0 ? t("partner_charts.done") : t("partner_charts.days_value", { count: rec.days_left })}</dd>
          </dl>
        </div>
      )}
    </Panel>
  );
}

/** Their net a day, the last 30 days: a profit above zero, a loss below it in red. */
function DailyPart({ data }: { data: PartnerCardData }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const reduceMotion = useReducedMotion();
  const money = (v: string) => formatMoney(v, lang);
  const dayLong = new Intl.DateTimeFormat(locale(lang), { day: "numeric", month: "short", timeZone: "UTC" });
  const date = (day: string) => dayLong.format(new Date(`${day}T00:00:00Z`));
  const rows: ChartRow[] = data.daily.map(({ day, net }) => {
    const v = Number(net);
    return {
      day, label: `${Number(day.slice(8, 10))}/${Number(day.slice(5, 7))}`, total: net, values: { net },
      s0: v > 0 ? v : 0, s1: v < 0 ? v : 0, top: v > 0 ? 0 : -1, bottom: v < 0 ? 1 : -1,
    };
  });
  const renderTooltip = ({ active, payload }: TooltipContentProps) => {
    const row = active ? (payload?.[0]?.payload as ChartRow | undefined) : undefined;
    if (!row) return null;
    return (
      <div className="home-tip">
        <div className="home-tip-head">
          {date(row.day)} · {t("home.day_net")} <b className="gp-num" data-negative={isLoss(row.total) || undefined}>{money(row.total)}</b>
        </div>
      </div>
    );
  };
  return (
    <ChartFrame title={t("pcard.daily_title")} legend={[{ key: "net", label: t("home.day_net"), color: PROFIT }]}
      summary={rows.length === 0 ? undefined : <PeriodSummary total={addDecimals(rows.map((r) => r.total))}
        totalLabel={t("pcard.period_net")} sub={t("home.period_days", { count: rows.length })} format={money} items={[]} />}>
      <div className="pcard-chart" dir="ltr">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={rows} stackOffset="sign" barCategoryGap="20%" margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid vertical={false} stroke="var(--gp-grid)" />
            <XAxis dataKey="label" tick={AXIS_TICK} tickLine={false} axisLine={false} minTickGap={16} />
            <YAxis tick={AXIS_TICK} tickLine={false} axisLine={false} width={52}
              tickFormatter={(v: number) => formatMoney(String(v), lang, Number.isInteger(v) ? 0 : 2)} />
            <ReferenceLine y={0} stroke="var(--gp-muted)" />
            <Tooltip content={renderTooltip} cursor={{ fill: "var(--gp-grid)", fillOpacity: 0.6 }} isAnimationActive={false} />
            {[PROFIT, LOSS].map((fill, i) => (
              <Bar key={fill} dataKey={`s${i}`} stackId="net" fill={fill} maxBarSize={14} isAnimationActive={!reduceMotion}
                shape={(p: BarShapeProps) => <Segment {...p} position={i} />} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartFrame>
  );
}

function ProjectsPart({ data }: { data: PartnerCardData }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const money = (v: string) => <span className="gp-num">{formatMoney(v, lang)}</span>;
  if (data.projects.length === 0) return null;
  return (
    <Panel title={t("pcard.projects_title")}>
      <Table.ScrollContainer minWidth={520}>
        <Table verticalSpacing="xs" className="gp-compact" aria-label={t("pcard.projects_title")}>
          <Table.Thead><Table.Tr>
            <Table.Th>{t("pay.project")}</Table.Th>
            <Table.Th>{t("pcard.put_in")}</Table.Th>
            <Table.Th>{t("pcard.ownership")}</Table.Th>
            <Table.Th>{t("pcard.project_net")}</Table.Th>
            <Table.Th>{t("pcard.project_owed")}</Table.Th>
          </Table.Tr></Table.Thead>
          <Table.Tbody>
            {data.projects.map((p) => (
              <Table.Tr key={p.id}>
                <Table.Td fw={600}>{p.name}</Table.Td>
                <Table.Td>{money(p.contributed)}</Table.Td>
                <Table.Td><span className="gp-num">{percentText(p.percent)}</span></Table.Td>
                <Table.Td c={isLoss(p.net) ? "bad" : undefined}>{money(p.net)}</Table.Td>
                <Table.Td fw={700} c={isLoss(p.owed) ? "bad" : undefined}>{money(p.owed)}<EstimatePart usd={p.estimated_owed} /><BillGapPart usd={p.electricity_bill} /></Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Panel>
  );
}

/** A price per kWh exactly as it was set: the local currency with at least its own places (3 for dinars),
 *  dollars with at least 2,
 *  and every stored decimal beyond that (trailing zeros dropped), so the figure shown is the figure set. */
function usePriceText() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  return (amount: string, currency: PriceCurrency) => (isLocalCode(currency) && !localIsUsd()
    ? t("electricity.rings.local", { value: ltr(formatNumber(amount, lang, priceDigits(amount, localDecimals()))) })
    : formatMoney(amount, lang, priceDigits(amount, 2)));
}

const SOURCE_KEY: Record<PriceSource, string> = { own: "pcard.applies_own", all: "pcard.applies_all", tariff: "pcard.applies_tariff" };

/** Their price for all projects now (or the panel's tariff), what each project pays today and why, the
 *  difference since their first own price, the edit form for those who manage partners, and the history. */
function ElectricityPart({ data, section }: { data: PartnerCardData; section: Section }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const manage = useAuth().can("manage_partners");
  const priceText = usePriceText();
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const wasEditing = useRef(false);
  useEffect(() => {
    // The form is gone (saved, cancelled or back to the grid price): focus goes back to where it came from.
    if (wasEditing.current && !editing) editButton.current?.focus();
    wasEditing.current = editing;
  }, [editing]);
  const { price, tariff_usd_per_kwh: tariff, history, saved_usd: saved, projects } = data.electricity;
  // The difference counts from their first own price (the history comes last-set first).
  const first = [...history].reverse().find((h) => h.amount !== null);
  const several = projects.length >= 2;
  const tariffText = tariff ? `${formatPrice(tariff, lang)}/${kwhUnit(lang)}` : "—";
  return (
    <Panel title={t("pcard.electricity_title")}
      actions={manage && <Button ref={editButton} size="xs" variant="default" disabled={editing} onClick={() => setEditing(true)}>{t("pcard.edit_price")}</Button>}>
      <Stack gap="xs">
        <div className="pcard-price" data-testid="pcard-price">
          {price ? (
            <>
              <span>{t(several ? "pcard.applies_all" : "pcard.own_price")}</span>
              <b className="gp-num">{priceText(price.amount, price.currency)}/{kwhUnit(lang)}</b>
              {isLocalCode(price.currency) && !localIsUsd() && price.usd_per_kwh && <span className="gp-num">({formatPrice(price.usd_per_kwh, lang)}/{kwhUnit(lang)})</span>}
              <span className="gp-hint">{t("pcard.since", { day: formatDay(price.since, lang) })}</span>
            </>
          ) : (
            <>
              <span>{t("pcard.grid_price")}</span>
              <b className="gp-num">{tariffText}</b>
            </>
          )}
        </div>
        {(several || projects.some((p) => p.applies === "own")) && (
          <ul className="pcard-list pcard-scopes" aria-label={t("pcard.per_project_title")}>
            {projects.map((p) => (
              <li key={p.id}>
                <span>{p.name}</span>
                <span className="gp-hint">{t(SOURCE_KEY[p.applies])}</span>
                <b className="gp-num">{p.price ? `${priceText(p.price.amount, p.price.currency)}/${kwhUnit(lang)}` : tariffText}</b>
              </li>
            ))}
          </ul>
        )}
        {first && (
          <Text size="sm">
            {t("pcard.saved", { day: formatDay(first.effective_from, lang) })}{" "}
            <b className="gp-num" dir="ltr" data-testid="pcard-saved">{formatMoney(saved, lang)}</b>
          </Text>
        )}
        {first && <p className="gp-hint pcard-flat">{t("pcard.saved_hint")}</p>}
        {editing && <PriceForm data={data} section={section} onDone={() => setEditing(false)} />}
        {history.length > 0 && (
          <>
            <Text size="sm" fw={600}>{t("pcard.history_title")}</Text>
            <ul className="pcard-list" aria-label={t("pcard.history_title")}>
              {[...history].reverse().map((h) => (
                <li key={`${h.effective_from}-${h.project_id ?? ALL}`}>
                  <span className="gp-num">{formatDay(h.effective_from, lang)}</span>
                  <span>{h.project ?? t("pcard.all_projects")}</span>
                  <b className="gp-num">{h.amount !== null ? `${priceText(h.amount, h.currency)}/${kwhUnit(lang)}`
                    : t(h.project_id === null || h.use_tariff ? "pcard.grid_price" : "pcard.applies_all")}</b>
                </li>
              ))}
            </ul>
          </>
        )}
      </Stack>
    </Panel>
  );
}

/** From today, for all their projects or the one chosen: an amount in the local currency or dollars, or the panel's
 *  tariff (all of them, or the chosen project alone), or (a project) their price for all projects. The server asks for the action
 *  password through the gate, like every other money change. */
function PriceForm({ data, section, onDone }: { data: PartnerCardData; section: Section; onDone: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  // In edit mode the new price joins the list of changes, saved with the others under one password.
  const edits = useEdits();
  const { price: allPrice, projects } = data.electricity;
  const usdOnly = localIsUsd();
  const rate = usdOnly ? null : usdPerLocal(data.electricity.local_usd);
  const [scope, setScope] = useState(ALL);
  const chosen = scope === ALL ? null : projects.find((p) => String(p.id) === scope) ?? null;
  // The price the scope has set itself: the form starts from its currency and can go back from it.
  const ownOf = (value: string) => {
    if (value === ALL) return allPrice;
    const p = projects.find((x) => String(x.id) === value);
    return p?.applies === "own" ? p.price : null;
  };
  const [currency, setCurrency] = useState<PriceCurrency>(allPrice ? asChoice(allPrice.currency) : rate ? "LOCAL" : "USD");
  const [amount, setAmount] = useState("");
  const [error, setError] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);
  // Opened after the window was: its own autofocus has passed, so the field is focused here.
  useEffect(() => { input.current?.focus(); }, []);
  const choose = (value: string) => {
    setScope(value);
    const own = ownOf(value);
    if (own) setCurrency(asChoice(own.currency));
  };
  const someOwn = projects.some((p) => p.applies === "own");
  // All of them go back to the grid when anything of theirs is priced.
  const allToGrid = !chosen && (allPrice !== null || someOwn);
  // A project: to the grid unless it is there already; to the price for all when there is one it does not follow.
  const projectToGrid = chosen !== null && chosen.applies !== "tariff";
  const projectFollows = chosen !== null && allPrice !== null && chosen.applies !== "all";
  const save = useMutation({
    // No mode with no amount: all of them back to the grid, as the server has always read it.
    mutationFn: (change: { amount: string | null; mode?: PriceMode }) => partnerCardApi.setPrice(data.id, {
      amount: change.amount, currency, kind: section, project_id: chosen?.id ?? null, ...(change.mode ? { mode: change.mode } : {}),
    }),
    onSuccess: (fresh) => {
      qc.setQueryData(["partners", "card", section, data.id], fresh);
      // Every other partners query, this partner's card on the other side included (today is recomputed
      // in every project they are in); only the card just written is left as it is.
      void qc.invalidateQueries({ queryKey: ["partners"], predicate: (q) => !(q.queryKey[1] === "card" && q.queryKey[2] === section && q.queryKey[3] === data.id) });
      for (const key of ["dashboard", "home", "reports", "dues", "project"]) void qc.invalidateQueries({ queryKey: [key] });
      notifications.show({ message: t("pcard.price_saved") });
      onDone();
    },
    onError: (e) => setError(errorMessage(t, e)),
  });
  const bad = amount !== "" && !AMOUNT_RE.test(amount);
  const usd = currency === "LOCAL" && rate && amount && !bad ? String(Number(amount) * rate) : null;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!amount) return setError(t("errors.required"));
    if (bad) return;
    setError(null);
    if (edits.editing) {
      const own = ownOf(scope);
      const body = { amount, currency, kind: section, project_id: chosen?.id ?? null };
      edits.stage({
        key: `price:${section}:${data.id}:${chosen?.id ?? "all"}`,
        label: t("edits.l_price", { name: data.name, scope: chosen?.name ?? t("pcard.all_projects") }),
        before: own ? priceLabel(own.amount, own.currency) : t("pcard.grid_price"),
        after: priceLabel(amount, currency), raw: amount,
        save: () => partnerCardApi.setPrice(data.id, body),
      });
      onDone();
      return;
    }
    save.mutate({ amount });
  };
  const priceLabel = (v: string, c: PriceCurrency) => (isLocalCode(c) && !usdOnly ? t("electricity.rings.local", { value: v }) : `${v}`);
  const pending = (mode: PriceMode | "grid_all") => save.isPending && (save.variables?.mode ?? (save.variables?.amount === null ? "grid_all" : "price")) === mode;
  const send = (change: { amount: null; mode?: PriceMode }) => { setError(null); save.mutate(change); };
  return (
    <form onSubmit={submit} className="pcard-form">
      <Stack gap="sm">
        {error && <Alert color="bad" variant="light" role="alert">{error}</Alert>}
        {(projects.length >= 2 || someOwn) && (
          <Chip.Group multiple={false} value={scope} onChange={choose}>
            <Group gap={6} wrap="wrap" role="radiogroup" aria-label={t("pcard.scope")}>
              <Chip value={ALL} size="xs" classNames={{ label: "pcard-chip" }}>{t("pcard.all_projects")}</Chip>
              {projects.map((p) => <Chip key={p.id} value={String(p.id)} size="xs" classNames={{ label: "pcard-chip" }}>{p.name}</Chip>)}
            </Group>
          </Chip.Group>
        )}
        <Group align="flex-end" gap="sm" wrap="wrap">
          <TextInput ref={input} label={t("pcard.amount")} value={amount} dir="ltr" inputMode="decimal" w={160}
            error={bad ? t("partners.invalid_amount") : undefined} onChange={(e) => setAmount(normalizeAmount(e.currentTarget.value))} />
          {!usdOnly && <SegmentedControl aria-label={t("pcard.currency")} value={currency} onChange={(v) => setCurrency(v as PriceCurrency)}
            data={[{ value: "LOCAL", label: t("pcard.local"), disabled: !rate }, { value: "USD", label: "$" }]} />}
        </Group>
        {usd && <Text size="xs" c="dimmed"><span className="gp-num">{formatPrice(usd, lang)}</span>/{kwhUnit(lang)}</Text>}
        <p className="gp-hint pcard-flat">{t("pcard.from_today")}</p>
        {!chosen && someOwn && <p className="gp-hint pcard-flat">{t("pcard.all_overrides")}</p>}
        <Group gap="sm" justify="flex-end" wrap="wrap">
          {allToGrid && (
            <Button variant="subtle" color="gray" loading={pending("grid_all")} disabled={save.isPending}
              onClick={() => send({ amount: null })}>{t("pcard.back_to_grid")}</Button>
          )}
          {projectToGrid && (
            <Button variant="subtle" color="gray" loading={pending("tariff")} disabled={save.isPending}
              onClick={() => send({ amount: null, mode: "tariff" })}>{t("pcard.project_to_grid")}</Button>
          )}
          {projectFollows && (
            <Button variant="subtle" color="gray" loading={pending("follow_all")} disabled={save.isPending}
              onClick={() => send({ amount: null, mode: "follow_all" })}>{t("pcard.project_follows_all")}</Button>
          )}
          <Button variant="default" onClick={onDone} disabled={save.isPending}>{t("common.cancel")}</Button>
          <Button type="submit" loading={pending("price")} disabled={save.isPending}>{t("common.save")}</Button>
        </Group>
      </Stack>
    </form>
  );
}

function PaymentsPart({ data, onLeave }: { data: PartnerCardData; onLeave: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  return (
    <Panel title={t("pcard.payments_title")}
      actions={<Anchor component={Link} to={`/?dues=${data.id}`} size="sm" onClick={onLeave}>{t("pcard.payments_link")}</Anchor>}>
      {data.payments.length === 0 ? <p className="gp-hint">{t("pcard.payments_none")}</p> : (
        <ul className="pcard-list" aria-label={t("pcard.payments_title")}>
          {data.payments.map((p) => (
            <li key={p.id}>
              <span className="gp-num">{formatDay(p.occurred_on, lang)}</span>
              <span>{t(`partners.tx_${p.kind}`)}{p.project ? ` · ${p.project}` : ""}</span>
              <b className="gp-num" dir="ltr" data-negative={isLoss(p.amount_usd) || undefined}>{formatMoney(p.amount_usd, lang)}</b>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
