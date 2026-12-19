import { Text, Textarea, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useEffect, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { AMOUNT_RE, partnersApi } from "../../api/partners";
import { FormModal, today } from "../../components/FormModal";
import { dueText } from "../../components/InvoiceModal";
import type { Language } from "../../i18n";
import { errorMessage, formatMoney, monthName, normalizeAmount } from "../../lib/format";
import type { Section } from "../../section";
import { n } from "./shared";

// The one pay window: a partner's month, or a project's electricity (here and on the bill panel). The
// action password is asked by the client's gate when the server wants it, so nothing here deals with it.

/** What the "paid" button is about to record. Left as it is, the whole amount is settled exactly. */
export interface Paying {
  title: string;
  due: string;
  bill?: boolean; // the electricity bill: its real amount can differ, and it has a number
  fixed?: boolean; // exactly what is open, so only the day is asked
  partial?: boolean; // a month's due: all of it, or a part (never more)
  early?: boolean; // before the due date: an optional reason is asked and kept
  note?: ReactNode; // the due date and how far it is
  save: (body: { day: string; amount?: string; reference?: string; notes?: string }) => Promise<unknown>;
  /** After it is saved: a month's payment opens that month's invoice. */
  onDone?: () => void;
}

export function PayForm({ paying, onClose }: { paying: Paying | null; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const qc = useQueryClient();
  const shown = paying ? n(paying.due).toFixed(2) : "";
  const [amount, setAmount] = useState(shown);
  const [day, setDay] = useState(today());
  const [reference, setReference] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setAmount(shown);
    setDay(today());
    setReference("");
    setNotes("");
    setError(null);
  }, [paying, shown]);
  const save = useMutation({
    mutationFn: () => paying!.save({
      day,
      ...(amount === shown ? {} : { amount: normalizeAmount(amount) }),
      ...(reference.trim() ? { reference: reference.trim() } : {}),
      ...(notes.trim() ? { notes: notes.trim() } : {}),
    }),
    onSuccess: () => {
      void qc.invalidateQueries();
      notifications.show({ message: t("pay.saved") });
      const done = paying?.onDone;
      onClose();
      done?.();
    },
    onError: (e) => setError(errorMessage(t, e)),
  });
  // Typed on a phone: Arabic digits, «٫» or a lone comma read as the plain number.
  const plain = normalizeAmount(amount);
  const bad = amount !== "" && (!AMOUNT_RE.test(plain) || n(plain) <= 0);
  const over = !bad && paying?.partial === true && n(plain) > n(paying.due) + 0.005;
  return (
    <FormModal title={paying?.title ?? ""} opened={paying !== null} onClose={onClose} error={error} busy={save.isPending}
      submitLabel={t("overviewPage.partners.pay_submit")}
      onSubmit={() => (!amount || !day ? setError(t("errors.required")) : bad || over ? undefined : save.mutate())}>
      <Text size="sm">{t(paying?.early ? "pay.due_so_far" : "pay.due")}: <b className="gp-num">{paying ? formatMoney(paying.due, lang) : ""}</b></Text>
      {paying?.note && <Text size="sm" c="dimmed">{paying.note}</Text>}
      {!paying?.fixed && <TextInput label={t("pay.amount")} description={t(paying?.bill ? "pay.amount_hint_bill" : paying?.early ? "pay.amount_hint_early" : paying?.partial ? "pay.amount_hint_part" : "pay.amount_hint")} value={amount} dir="ltr" inputMode="decimal"
        error={bad ? t("partners.invalid_amount") : over ? t("pay.over_due") : undefined} onChange={(e) => setAmount(e.currentTarget.value.trim())} />}
      {paying?.early && <Textarea label={t("pay.reason")} description={t("pay.reason_hint")} value={notes} maxLength={500} rows={2}
        onChange={(e) => setNotes(e.currentTarget.value)} />}
      <TextInput type="date" label={t("pay.date")} value={day} max={today()} dir="ltr" onChange={(e) => setDay(e.currentTarget.value)} />
      {paying?.bill && <TextInput label={t("pay.reference")} value={reference} maxLength={128} onChange={(e) => setReference(e.currentTarget.value)} />}
    </FormModal>
  );
}

/** Whole days from today to an ISO day (negative once it has passed). */
const daysUntil = (day: string) => Math.round((Date.parse(day) - Date.parse(today())) / 86_400_000);

/** Paying one partner's month: all that is open on an ended month, or a part of it; on the running
 *  month, a withdrawal before the due date with an optional reason (kept and shown on the invoice). */
export function monthPaying(t: TFunction, lang: Language, o: {
  section: Section; partnerId: number; name: string; month: string; running: boolean;
  dueOn: string; daysLeft?: number; open: string; onDone?: () => void;
}): Paying {
  return {
    title: t(o.running ? "duesPage.early_title" : "duesPage.pay_title", { name: o.name, month: monthName(o.month, lang) }),
    due: o.open,
    partial: true,
    early: o.running,
    note: o.dueOn ? dueText(t, lang, o.dueOn, o.daysLeft ?? daysUntil(o.dueOn)) : undefined,
    save: ({ day, amount, notes }) => partnersApi.payMonth({
      kind: o.section, partner_id: o.partnerId, month: o.month, occurred_on: day,
      ...(amount ? { amount_usd: amount } : o.running ? { amount_usd: n(o.open).toFixed(2) } : {}),
      ...(notes ? { notes } : {}),
    }),
    onDone: o.onDone,
  };
}

/** Paying what is still open of a project's electricity (all of it, or the real bill's amount). Left
 *  as it is, the partners table sends no amount (the server settles all that is open, as the old
 *  partners page did) and a month's line sends that month's open amount (as the old dues page did). */
export function electricityPaying(t: TFunction, o: { projectId: number; project: string; due: string; month?: boolean }): Paying {
  return {
    title: t("pay.electricity_pay_title", { name: o.project }),
    due: o.due,
    bill: true,
    save: ({ day, amount, reference }) => partnersApi.payElectricity({
      project_id: o.projectId, paid_on: day,
      ...(amount ? { amount_usd: amount } : o.month ? { amount_usd: o.due } : {}),
      ...(reference ? { reference } : {}),
    }),
  };
}
