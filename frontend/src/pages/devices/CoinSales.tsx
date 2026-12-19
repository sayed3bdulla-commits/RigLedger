import { Alert, Badge, Button, Loader, NativeSelect, SegmentedControl, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { projectApi, type HoldingSale, type SaleCurrency, type Wallets } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { Panel } from "../../components/ui/Panel";
import { StatusPill } from "../../components/ui/StatusPill";
import type { Language } from "../../i18n";
import { errorMessage, formatDateTime, formatDay, formatMoney, locale, normalizeAmount, trimDecimal } from "../../lib/format";
import { addDecimals } from "../../lib/figures";
import { currencyCode, localIsUsd } from "../../lib/panel";

/** A coin amount for reading: tiny ones keep their digits instead of showing as 0. Display only. */
export function coinText(value: string, lang: Language, digits = 4): string {
  const size = Math.abs(Number(value));
  return new Intl.NumberFormat(locale(lang), { maximumFractionDigits: size > 0 && size < 0.01 ? 8 : digits }).format(value as unknown as number);
}

export function coinList(map: Record<string, string>, lang: Language): string {
  return Object.entries(map).filter(([, v]) => Number(v) !== 0).map(([c, v]) => `${coinText(v, lang)} ${c}`).join(" + ") || "0";
}

/** A dollar difference with its sign always printed ("+$0.34", "-$1.65"). Display only. */
function signed(value: string, lang: Language): string {
  const text = formatMoney(value, lang);
  return text.includes("-") ? text : text.replace("$", "+$");
}

function Difference({ value, lang }: { value: string; lang: Language }) {
  // A gap that rounds to zero is no movement: a dash, not a green arrow beside "+$0.00".
  if (Math.abs(Number(value)) < 0.005) return <span className="gp-num">—</span>;
  const text = signed(value, lang);
  const up = !text.includes("-");
  return (
    <span className="gp-num" data-trend={up ? "up" : "down"}>
      <StatusPill tone={up ? "good" : "bad"} icon={up ? "▲" : "▼"} label={text} />
    </span>
  );
}

const AMOUNT = /^\d{1,11}(\.\d{1,3})?$/;
const UNITS = /^\d{1,20}(\.\d{1,18})?$/;

function CurrencyPick({ value, onChange }: { value: SaleCurrency; onChange: (v: SaleCurrency) => void }) {
  const { t } = useTranslation();
  // With the dollar as the local currency there is nothing to choose.
  if (localIsUsd()) return null;
  return (
    <SegmentedControl size="sm" value={value} onChange={(v) => onChange(v as SaleCurrency)} aria-label={t("sale.currency")}
      data={[{ value: "USD", label: t("sale.usd") }, { value: "LOCAL", label: t("sale.local") }]} />
  );
}

/** What a sale really brought, over the panel's market-price entry (or an earlier one of the owner's). */
function FixAmount({ sale, onDone }: { sale: HoldingSale; onDone: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState<SaleCurrency>("USD");
  const save = useMutation({
    mutationFn: () => projectApi.setSaleAmount(sale.id, normalizeAmount(amount), currency),
    onSuccess: () => { onDone(); void qc.invalidateQueries(); },
  });
  const valid = AMOUNT.test(normalizeAmount(amount)) && Number(normalizeAmount(amount)) > 0;
  const submit = (e: FormEvent) => { e.preventDefault(); if (valid) save.mutate(); };
  return (
    <form onSubmit={submit} className="holdings-form">
      <TextInput size="xs" label={t("holdings.fix_label")} value={amount} inputMode="decimal" dir="ltr" data-autofocus
        onChange={(e) => setAmount(e.currentTarget.value)} />
      <CurrencyPick value={currency} onChange={setCurrency} />
      <Button size="compact-sm" type="submit" disabled={!valid} loading={save.isPending}>{t("holdings.save")}</Button>
      <Button size="compact-sm" variant="subtle" color="gray" onClick={onDone}>{t("common.cancel")}</Button>
      {save.error && <Alert color="bad" variant="light" role="alert" w="100%">{errorMessage(t, save.error)}</Alert>}
    </form>
  );
}

/** A sale of coins the panel can't see leave (the ASIC's coins, paid to the owner's own wallet). */
function SellCoins({ held, onDone }: { held: Record<string, string>; onDone: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const coins = Object.keys(held);
  const [coin, setCoin] = useState(coins[0] ?? "");
  const [units, setUnits] = useState("");
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState<SaleCurrency>("USD");
  const save = useMutation({
    mutationFn: () => projectApi.recordCoinSale({ kind: "asic", coin, units: normalizeAmount(units), amount: normalizeAmount(amount), currency }),
    onSuccess: () => { onDone(); void qc.invalidateQueries(); },
  });
  // Typed on a phone: Arabic digits, «٫» or a lone comma read as the plain number.
  const u = normalizeAmount(units), a = normalizeAmount(amount);
  const valid = !!coin && UNITS.test(u) && Number(u) > 0 && Number(u) <= Number(held[coin] ?? 0) + 1e-8
    && AMOUNT.test(a) && Number(a) > 0;
  const submit = (e: FormEvent) => { e.preventDefault(); if (valid) save.mutate(); };
  return (
    <form onSubmit={submit} className="holdings-form" aria-label={t("holdings.sell")}>
      <NativeSelect size="xs" label={t("holdings.sell_coin")} value={coin} data={coins} onChange={(e) => setCoin(e.currentTarget.value)} />
      <TextInput size="xs" label={t("holdings.sell_units")} value={units} inputMode="decimal" dir="ltr"
        description={t("holdings.held_of", { amount: `${coinText(held[coin] ?? "0", lang)} ${coin}` })}
        onChange={(e) => setUnits(e.currentTarget.value)} />
      <TextInput size="xs" label={t("holdings.sell_amount")} value={amount} inputMode="decimal" dir="ltr"
        onChange={(e) => setAmount(e.currentTarget.value)} />
      <CurrencyPick value={currency} onChange={setCurrency} />
      <Button size="compact-sm" type="submit" disabled={!valid} loading={save.isPending}>{t("holdings.sell_save")}</Button>
      <Button size="compact-sm" variant="subtle" color="gray" onClick={onDone}>{t("common.cancel")}</Button>
      {save.error && <Alert color="bad" variant="light" role="alert" w="100%">{errorMessage(t, save.error)}</Alert>}
    </form>
  );
}

/** The last entry, taken back after asking once (the ones before it can't be: later sales were divided
 *  from what they left). */
function Undo({ id, onDone }: { id: number; onDone: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const undo = useMutation({ mutationFn: () => projectApi.undoSale(id), onSuccess: () => { onDone(); void qc.invalidateQueries(); } });
  return (
    <div className="holdings-sold-row">
      <span>{t("sale.undo_sure")}</span>
      <Button size="compact-sm" color="bad" loading={undo.isPending} onClick={() => undo.mutate()}>{t("sale.undo")}</Button>
      <Button size="compact-sm" variant="default" onClick={onDone}>{t("common.cancel")}</Button>
      {undo.error && <Alert color="bad" variant="light" role="alert" w="100%">{errorMessage(t, undo.error)}</Alert>}
    </div>
  );
}

/** «مبيعات العملات» (ASIC side): what was sold of its coins and what it brought, and for those who manage
 *  partners the ways to correct it: the real amount of a sale the panel entered at the market price, a
 *  sale of coins it can't see leave, and taking the last entry back. Whose the coins are, and what the
 *  unsold ones are worth, stays inside what each partner is owed and isn't shown here. */
function CoinSales({ wallets }: { wallets: Wallets }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const manage = useAuth().can("manage_partners");
  const [selling, setSelling] = useState(false);
  const [acting, setActing] = useState<{ id: number; what: "fix" | "undo" } | null>(null);
  const held: Record<string, string> = {};
  for (const coin of wallets.holdings?.outside ?? []) {
    const units = addDecimals((wallets.holdings?.partners ?? []).map((p) => p.coins[coin] ?? "0"));
    if (Number(units) > 0) held[coin] = units;
  }
  const list = wallets.holdings?.sales ?? [];
  const undoable = wallets.sales?.sales.find((s) => s.can_undo)?.id;
  const done = () => setActing(null);
  return (
    <Panel title={t("holdings.panel_title")} hint={t("holdings.hint_asic")}
      actions={manage && Object.keys(held).length > 0 && !selling
        ? <Button size="compact-sm" variant="default" onClick={() => setSelling(true)}>{t("holdings.sell")}</Button> : undefined}>
      {selling && <SellCoins held={held} onDone={() => setSelling(false)} />}
      {list.length === 0 && <p className="gp-hint">{t("holdings.none")}</p>}
      {list.length > 0 && (
        <ul className="holdings-sold-list" aria-label={t("holdings.sold_title")}>
          {list.map((s) => {
            const now = acting?.id === s.id ? acting.what : null;
            return (
              <li key={s.id}>
                <div className="holdings-sold-row">
                  <span className="gp-hint">{s.left_at ? formatDateTime(s.left_at, lang) : formatDay(s.sold_on, lang)}</span>
                  <span className="gp-num" dir="ltr">{coinList(s.coins, lang)}</span>
                  <span>{t("holdings.sold_for")} <b className="gp-num">{formatMoney(s.proceeds_usd, lang)}</b></span>
                  {s.currency !== "USD" && !localIsUsd() && <span className="gp-num gp-hint" dir="ltr">{trimDecimal(s.amount)} {currencyCode(s.currency)}</span>}
                  <span className="gp-hint">{t("holdings.booked")} <span className="gp-num">{formatMoney(s.book_usd, lang)}</span></span>
                  <Difference value={s.difference_usd} lang={lang} />
                  {s.auto && <Badge size="sm" variant="light" color="gray">{t("holdings.sold_auto")}</Badge>}
                  {manage && !now && (
                    <Button size="compact-sm" variant="subtle" onClick={() => setActing({ id: s.id, what: "fix" })}>{t("holdings.fix")}</Button>
                  )}
                  {manage && !now && s.id === undoable && (
                    <Button size="compact-sm" variant="subtle" color="bad" onClick={() => setActing({ id: s.id, what: "undo" })}>{t("sale.undo")}</Button>
                  )}
                </div>
                {now === "fix" && <FixAmount sale={s} onDone={done} />}
                {now === "undo" && <Undo id={s.id} onDone={done} />}
              </li>
            );
          })}
        </ul>
      )}
    </Panel>
  );
}

/** The ASIC side's coin sales, read once its part is opened. */
export function AsicCoinSales() {
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["project", "wallets", "asic"], queryFn: () => projectApi.wallets("asic") });
  if (q.error) return <Alert color="bad" variant="light" role="alert">{errorMessage(t, q.error)}</Alert>;
  return q.data ? <CoinSales wallets={q.data} /> : <Loader size="sm" />;
}
