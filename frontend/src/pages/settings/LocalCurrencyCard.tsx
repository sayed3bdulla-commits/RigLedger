import { Alert, Button, Group, Loader, Select, SegmentedControl, SimpleGrid, Switch, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconAlertTriangle, IconLock, IconRefresh } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client";
import { opsApi } from "../../api/operations";
import { useAuth } from "../../auth/AuthProvider";
import { ConfirmModal } from "../../components/ConfirmModal";
import { today } from "../../components/FormModal";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { CODE_RE, currencyPresets, presetFor, type CurrencyFields } from "../../lib/currencies";
import { errorMessage, formatDateTime, normalizeAmount, trimDecimal } from "../../lib/format";
import { formatNumber } from "../../lib/figures";
import { isPegRate, readCurrency, type LocalCurrency } from "../../lib/panel";

const CUSTOM = "custom";
/** A positive amount with at most 8 decimals, as the field's message says. */
const RATE_RE = /^\d{1,12}(\.\d{1,8})?$/;
/** The stored rate as the field shows it: rounded to the 8 places the field takes ("2.659574468085106383"
 *  → "2.65957447"), so an untouched field is never wrong. */
const rateShown = (usd: string) => trimDecimal(Number(usd).toFixed(8));

/** The fields PUT /api/settings/local_currency takes, from what the server says now. */
function fieldsOf(c: LocalCurrency): CurrencyFields {
  return {
    code: c.code, name_en: c.name_en, name_ar: c.name_ar, symbol_en: c.symbol_en, symbol_ar: c.symbol_ar,
    decimals: c.decimals, subunit_en: c.subunit_en || null, subunit_ar: c.subunit_ar || null,
  };
}

/** What the server refused, in words: the two refusals of this card first. */
function refusal(t: TFunction, err: unknown): string {
  if (err instanceof ApiError && err.code === "currency_in_use") {
    const count = Number(err.info?.count);
    return t("settings.lc.err_in_use", { count: Number.isFinite(count) && count > 0 ? count : 1 });
  }
  // The server says which rule in `message` (a rate on a taken or future day, one already used…).
  if (err instanceof ApiError && (err.code === "bad_currency" || err.code === "rate_in_use")) {
    const why = err.info?.message;
    return typeof why === "string" && why ? errorMessage(t, new ApiError(422, why)) : t("settings.lc.err_bad");
  }
  return errorMessage(t, err);
}

/** The amount as the currency writes it, in the reader's language: «1,234.500 د.ب», «1,234.50 SR». */
function sample(f: CurrencyFields, lang: Language, value = 1234.5): string {
  const sign = (lang === "ar" ? f.symbol_ar : f.symbol_en) || f.code;
  return `⁦${formatNumber(value, lang, f.decimals)} ${sign}⁩`;
}

/** «العملة المحلية» in Settings › General (round 6): the install's own currency for everything local
 *  (electricity, bills, expenses, partner prices, invoices), picked from common currencies or entered by
 *  hand; its rate to the dollar by hand or once a day automatically. Once amounts are stored in it, its
 *  code and decimals are locked (the server refuses with 409 currency_in_use); names always change. */
export function LocalCurrencyCard() {
  const { t } = useTranslation();
  const settings = useQuery({ queryKey: ["settings", "current"], queryFn: opsApi.settings });
  const current = readCurrency(settings.data?.local_currency);
  return (
    <Panel title={t("settings.lc.title")} hint={t("settings.lc.hint")} className="lc">
      <ErrorAlert error={settings.error} />
      {settings.isPending ? <Loader size="sm" /> : current ? (
        <div className="lc-body">
          <Summary c={current} />
          {/* A fresh form whenever the server's answer changes (saved here or elsewhere). */}
          <CurrencyForm key={JSON.stringify(fieldsOf(current))} c={current} />
          <RatePart key={`${current.code}:${current.rate?.usd_per_unit ?? ""}:${current.auto_rate}`} c={current} />
        </div>
      ) : (
        <Text size="sm" c="dimmed">{t("settings.lc.unknown")}</Text>
      )}
    </Panel>
  );
}

/** The currency in force at a glance: its sign, names, places, sub-unit and rate. */
function Summary({ c }: { c: LocalCurrency }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const sign = (lang === "ar" ? c.symbol_ar : c.symbol_en) || c.code;
  return (
    <div className="lc-summary">
      <span className="lc-sign" aria-hidden>{sign}</span>
      <div className="lc-summary-main">
        <div className="lc-summary-title">
          <b>{lang === "ar" ? c.name_ar || c.code : c.name_en || c.code}</b>
          <span className="lc-code" dir="ltr">{c.code}</span>
          {c.in_use && <span className="lc-badge" data-tone="lock"><IconLock size={12} aria-hidden />{t("settings.lc.in_use_badge")}</span>}
        </div>
        <ul className="lc-facts">
          <li>{t("settings.lc.decimals_v", { count: c.decimals })}</li>
          {c.subunit_factor !== null && (
            <li dir="ltr">{t("settings.lc.per_unit", { code: c.code, factor: formatNumber(c.subunit_factor, lang), sub: lang === "ar" ? c.subunit_ar || c.subunit_en : c.subunit_en || c.subunit_ar })}</li>
          )}
          {c.is_usd ? <li>{t("settings.lc.usd_short")}</li> : c.rate ? (
            <li dir="ltr" className="gp-num">1 {c.code} = {trimDecimal(Number(c.rate.usd_per_unit).toFixed(6))} USD</li>
          ) : (
            <li className="lc-warn">{t("settings.lc.no_rate_short")}</li>
          )}
          {!c.is_usd && isPegRate(c.rate) && <li>{t("settings.lc.peg_note")}</li>}
        </ul>
      </div>
    </div>
  );
}

/** Pick a common currency (everything filled) or enter one by hand. */
function CurrencyForm({ c }: { c: LocalCurrency }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const canEdit = useAuth().can("admin");
  const qc = useQueryClient();
  const start = fieldsOf(c);
  const [f, setF] = useState<CurrencyFields>(start);
  const [custom, setCustom] = useState(!presetFor(c.code));
  const [error, setError] = useState<string | null>(null);
  const locked = c.in_use;
  const set = (patch: Partial<CurrencyFields>) => { setF((x) => ({ ...x, ...patch })); setError(null); };
  const choose = (value: string | null) => {
    if (!value) return;
    if (value === CUSTOM) { setCustom(true); return; }
    const p = presetFor(value);
    if (p) { setCustom(false); setF({ ...p }); setError(null); }
  };
  const badCode = !CODE_RE.test(f.code);
  const missing = !f.name_en.trim() || !f.name_ar.trim() || !f.symbol_en.trim() || !f.symbol_ar.trim();
  const body: CurrencyFields = {
    ...f, code: f.code.trim().toUpperCase(), name_en: f.name_en.trim(), name_ar: f.name_ar.trim(),
    symbol_en: f.symbol_en.trim(), symbol_ar: f.symbol_ar.trim(),
    // No sub-unit without decimal places to count it in.
    subunit_en: f.decimals > 0 && f.subunit_en?.trim() ? f.subunit_en.trim() : null,
    subunit_ar: f.decimals > 0 && f.subunit_ar?.trim() ? f.subunit_ar.trim() : null,
  };
  const changed = JSON.stringify(body) !== JSON.stringify(start);
  const save = useMutation({
    mutationFn: () => opsApi.setLocalCurrency(body),
    onSuccess: () => {
      // Every figure in the local currency reads again with the new names and places.
      void qc.invalidateQueries();
      notifications.show({ message: t("settings.lc.saved") });
    },
    onError: (err) => setError(refusal(t, err)),
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (badCode || missing) { setError(t("common.required")); return; }
    if (changed) save.mutate();
  };
  const presetValue = custom ? CUSTOM : f.code;
  const subName = lang === "ar" ? body.subunit_ar ?? body.subunit_en : body.subunit_en ?? body.subunit_ar;

  return (
    <form className="lc-form" onSubmit={submit} noValidate aria-label={t("settings.lc.title")}>
      {error && <Alert color="bad" variant="light" role="alert">{error}</Alert>}
      {locked && (
        <Alert color="gray" variant="light" icon={<IconLock size={16} aria-hidden />} className="lc-locked">
          {t("settings.lc.in_use_note", { code: c.code })}
        </Alert>
      )}
      <SimpleGrid cols={{ base: 1, sm: 3 }} spacing="sm">
        <Select label={t("settings.lc.preset")} value={presetValue} onChange={choose} allowDeselect={false} searchable
          disabled={!canEdit || locked} comboboxProps={{ withinPortal: true }}
          data={[
            ...currencyPresets().map((p) => ({ value: p.code, label: `${p.code} · ${lang === "ar" ? p.name_ar : p.name_en}` })),
            { value: CUSTOM, label: t("settings.lc.custom") },
          ]} />
        <TextInput label={t("settings.lc.code")} value={f.code} dir="ltr" maxLength={3} disabled={!canEdit || locked || !custom}
          onChange={(e) => set({ code: e.currentTarget.value.toUpperCase().replace(/[^A-Z]/g, "") })}
          error={!locked && f.code !== "" && badCode ? t("settings.lc.err_code") : undefined} />
        <div>
          <Text component="label" size="sm" fw={500} id="lc-decimals" className="lc-label">{t("settings.lc.decimals")}</Text>
          <SegmentedControl fullWidth aria-labelledby="lc-decimals" value={String(f.decimals)} disabled={!canEdit || locked}
            onChange={(v) => set({ decimals: Number(v) })} data={["0", "1", "2", "3"]} />
        </div>
      </SimpleGrid>
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="sm">
        <TextInput label={t("settings.lc.name_en")} value={f.name_en} dir="ltr" disabled={!canEdit} maxLength={60}
          onChange={(e) => set({ name_en: e.currentTarget.value })} />
        <TextInput label={t("settings.lc.name_ar")} value={f.name_ar} dir="rtl" disabled={!canEdit} maxLength={60}
          onChange={(e) => set({ name_ar: e.currentTarget.value })} />
        <TextInput label={t("settings.lc.symbol_en")} value={f.symbol_en} dir="ltr" disabled={!canEdit} maxLength={8}
          onChange={(e) => set({ symbol_en: e.currentTarget.value })} />
        <TextInput label={t("settings.lc.symbol_ar")} value={f.symbol_ar} dir="rtl" disabled={!canEdit} maxLength={8}
          onChange={(e) => set({ symbol_ar: e.currentTarget.value })} />
        <TextInput label={t("settings.lc.subunit_en")} value={f.subunit_en ?? ""} dir="ltr" disabled={!canEdit || f.decimals === 0} maxLength={30}
          onChange={(e) => set({ subunit_en: e.currentTarget.value })} />
        <TextInput label={t("settings.lc.subunit_ar")} value={f.subunit_ar ?? ""} dir="rtl" disabled={!canEdit || f.decimals === 0} maxLength={30}
          onChange={(e) => set({ subunit_ar: e.currentTarget.value })} />
      </SimpleGrid>
      <div className="lc-preview" aria-live="polite">
        <span className="lc-preview-label">{t("settings.lc.preview")}</span>
        <span className="gp-num">{sample(body, lang)}</span>
        <span className="lc-preview-sep" aria-hidden>·</span>
        <span>{body.decimals > 0 && subName
          ? t("settings.lc.price_in_sub", { sub: subName })
          : t("settings.lc.price_in_main", { code: body.code || "—" })}</span>
      </div>
      {canEdit && (
        <Group justify="flex-end" gap="sm">
          {changed && <Button variant="default" onClick={() => { setF(start); setCustom(!presetFor(c.code)); setError(null); }} disabled={save.isPending}>{t("settings.lc.reset")}</Button>}
          <Button type="submit" loading={save.isPending} disabled={!changed}>{t("common.save")}</Button>
        </Group>
      )}
    </form>
  );
}

/** Dollars for one unit: by hand, or once a day from open.er-api.com. None for the dollar itself. */
function RatePart({ c }: { c: LocalCurrency }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const canEdit = useAuth().can("admin");
  const qc = useQueryClient();
  const shown = c.rate ? rateShown(c.rate.usd_per_unit) : "";
  const peg = isPegRate(c.rate);
  const [rate, setRate] = useState(shown);
  // Empty: from today. A past day puts the days since then right at the new rate.
  const [from, setFrom] = useState("");
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const done = (message: string) => { void qc.invalidateQueries(); notifications.show({ message }); };
  const saveRate = useMutation({
    mutationFn: () => opsApi.setLocalRate(rate, from || undefined),
    onSuccess: () => done(t("settings.lc.rate_saved")),
    onError: (err) => setError(refusal(t, err)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => opsApi.deleteLocalRate(id),
    onSuccess: () => { setDeleting(false); done(t("settings.lc.rate_deleted")); },
    onError: (err) => { setDeleting(false); setError(refusal(t, err)); },
  });
  const auto = useMutation({
    mutationFn: (value: boolean) => opsApi.setAutoRate(value),
    onSuccess: (_r, value) => done(t(value ? "settings.lc.auto_on" : "settings.lc.auto_off")),
    onError: (err) => setError(refusal(t, err)),
  });
  if (c.is_usd) {
    return (
      <section className="lc-rate" aria-label={t("settings.lc.rate_title")}>
        <h3 className="lc-sub-title">{t("settings.lc.rate_title")}</h3>
        <Text size="sm" c="dimmed">{t("settings.lc.usd_note")}</Text>
      </section>
    );
  }
  const changed = rate !== shown && rate !== "";
  // Checked once the person types: the stored rate as it opens is never called wrong.
  const bad = changed && (!RATE_RE.test(rate) || !(Number(rate) > 0));
  const submit = (e: FormEvent) => { e.preventDefault(); if (changed && !bad) { setError(null); saveRate.mutate(); } };
  const inverse = !bad && Number(rate) > 0 ? trimDecimal((1 / Number(rate)).toFixed(6)) : null;
  return (
    <section className="lc-rate" aria-label={t("settings.lc.rate_title")}>
      <h3 className="lc-sub-title">{t("settings.lc.rate_title")}</h3>
      {error && <Alert color="bad" variant="light" role="alert">{error}</Alert>}
      {!c.rate && (
        <Alert color="warn" variant="light" icon={<IconAlertTriangle size={16} aria-hidden />}>{t("settings.lc.no_rate", { code: c.code })}</Alert>
      )}
      <form className="lc-rate-row" onSubmit={submit} noValidate aria-label={t("settings.lc.rate_title")}>
        <TextInput label={t("settings.lc.rate_label", { code: c.code })} value={rate} dir="ltr" inputMode="decimal" w={260} maw="100%"
          disabled={!canEdit} placeholder="0.00" onChange={(e) => { setRate(normalizeAmount(e.currentTarget.value)); setError(null); }}
          rightSection={<span className="lc-affix">USD</span>} rightSectionWidth={46}
          error={bad ? t("common.invalid_amount") : undefined}
          description={inverse ? <span dir="ltr">1 USD = {inverse} {c.code}</span> : undefined} />
        {canEdit && changed && (
          <TextInput type="date" label={t("settings.lc.rate_from")} description={t("settings.lc.rate_from_hint")} value={from}
            max={today()} w={180} onChange={(e) => setFrom(e.currentTarget.value)} />
        )}
        {canEdit && changed && <Button type="submit" loading={saveRate.isPending} disabled={bad} mt={24}>{t("common.save")}</Button>}
      </form>
      {peg ? (
        <Text size="xs" c="dimmed" className="lc-rate-meta">{t("settings.lc.peg_note")}</Text>
      ) : c.rate?.as_of && (
        <Text size="xs" c="dimmed" className="lc-rate-meta">
          <IconRefresh size={12} aria-hidden /> {t("settings.lc.rate_as_of", {
            when: formatDateTime(c.rate.as_of, lang),
            source: t(c.rate.source === "open.er-api" ? "settings.lc.src_auto" : "settings.lc.src_manual"),
          })}
        </Text>
      )}
      {canEdit && c.rate?.id != null && (
        <Group>
          <Button size="compact-sm" variant="subtle" color="bad" onClick={() => setDeleting(true)}>{t("settings.lc.rate_delete")}</Button>
        </Group>
      )}
      <ConfirmModal opened={deleting} onClose={() => setDeleting(false)} busy={remove.isPending}
        title={t("settings.lc.rate_delete_title")} body={t("settings.lc.rate_delete_body", { code: c.code })}
        confirmLabel={t("settings.lc.rate_delete_yes")} onConfirm={() => { if (c.rate?.id != null) remove.mutate(c.rate.id); }} />
      <Switch checked={c.auto_rate} disabled={!canEdit || auto.isPending} onChange={(e) => auto.mutate(e.currentTarget.checked)}
        label={t("settings.lc.auto")} description={t("settings.lc.auto_hint")} />
    </section>
  );
}
