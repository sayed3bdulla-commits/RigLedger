import { Alert, Button, Loader, Select, Table, Text, TextInput } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client";
import { opsApi } from "../../api/operations";
import { saladApi, type SaladEntry, type SaladMachine, type SaladOverview } from "../../api/salad";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE, FormModal, optional, today } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import { StatusDot } from "../../components/ui/StatusDot";
import type { Language } from "../../i18n";
import { errorMessage, formatCost, formatDateTime, formatDay, formatMoney, localNow, normalizeAmount, voidReason } from "../../lib/format";
import { useSection } from "../../section";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

const DAY = 86_400_000;

/** The Salad card, at the top of «ربط المنصات». Salad's app runs on graphics cards only, so the ASIC
 *  side has none. */
export function SaladSlot() {
  const { section } = useSection();
  return section === "gpu" ? <SaladCard /> : null;
}

/** The server's refusal in the panel's words (short codes, api/salad.py); anything else as elsewhere. */
function refusal(t: TFunction, error: unknown): string {
  const own = error instanceof ApiError ? t(`saladUi.errors.${error.code}`, { defaultValue: "" }) : "";
  if (own) return own;
  // A code this page doesn't know yet is still a refusal, not a fault: said as the server gave it.
  if (error instanceof ApiError && (error.status === 409 || error.status === 422) && !error.code.includes(" "))
    return t("errors.rejected", { detail: error.code });
  return errorMessage(t, error);
}

/** One change to Salad's figures. They reach every page (income, dues, state), so all are read again. */
function useChange<T>(change: () => Promise<T>, onDone: (result: T) => void) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: change, onSuccess: (result) => { void qc.invalidateQueries(); onDone(result); } });
}

/** Which machines work on Salad, and Salad's lifetime earnings as the owner reads them in the app.
 *  The panel never signs in to Salad: its terms forbid automated use of an account. */
function SaladCard() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const edit = useAuth().can("edit_operations");
  const q = useQuery({ queryKey: ["salad", "overview"], queryFn: saladApi.overview, refetchInterval: 60_000 });
  const [form, setForm] = useState<"machine" | "entry" | null>(null);
  const [ending, setEnding] = useState<SaladMachine | null>(null);
  const [removing, setRemoving] = useState<SaladMachine | null>(null);
  const [voiding, setVoiding] = useState<SaladEntry | null>(null);
  const [saved, setSaved] = useState<SaladEntry | null>(null);
  const d = q.data;
  // The reply also has the machines that stopped (an entry may be for one); the table, only those on Salad.
  const running = d?.machines.filter((m) => !m.until) ?? [];
  return (
    <Panel title={t("saladUi.title")} hint={t("saladUi.intro")}
      actions={edit && d && <>
        <Button size="xs" variant="default" onClick={() => setForm("machine")}>{t("saladUi.add_machine")}</Button>
        <Button size="xs" onClick={() => setForm("entry")}>{t("saladUi.enter")}</Button>
      </>}>
      {q.isPending && <Loader size="sm" />}
      <ErrorAlert error={q.error} />
      {d && (
        <>
          {running.length === 0 ? <Text size="sm">{t("saladUi.no_machines")}</Text>
            : <Machines machines={running} onEnd={edit ? setEnding : undefined} onRemove={edit ? setRemoving : undefined} />}
          <p className="gp-hint gp-note">
            {t("saladUi.estimate", { amount: formatCost(d.estimate_since_last_usd, lang) })}{" · "}{sinceLast(t, d.last_entry_at)}
          </p>
          {saved && (
            <Alert color="good" variant="light" role="status" mt="sm" withCloseButton closeButtonLabel={t("common.close")} onClose={() => setSaved(null)}>
              {savedText(t, saved, lang)}
            </Alert>
          )}
          {d.entries.length > 0 && <Entries entries={d.entries} onVoid={edit ? setVoiding : undefined} />}
        </>
      )}
      {form === "machine" && d && <AddMachine taken={running} onClose={() => setForm(null)} />}
      {form === "entry" && d && <EnterEarnings data={d} onClose={() => setForm(null)} onSaved={(e) => { setSaved(e); setForm(null); }} />}
      {ending && <EndMachine machine={ending} onClose={() => setEnding(null)} />}
      {removing && <RemoveMachine machine={removing} onClose={() => setRemoving(null)} />}
      {voiding && <VoidEntry entry={voiding} onClose={() => setVoiding(null)} onDone={() => { setSaved(null); setVoiding(null); }} />}
    </Panel>
  );
}

function sinceLast(t: TFunction, at: string | null): string {
  if (!at) return t("saladUi.no_entries");
  const days = Math.floor((Date.now() - Date.parse(at)) / DAY);
  return days < 1 ? t("saladUi.last_today") : t("saladUi.last_days", { count: days });
}

/** A first figure with no start day only marks where counting begins. */
const isStart = (e: SaladEntry) => e.from === null && Number(e.earned_usd ?? 0) === 0;

function savedText(t: TFunction, e: SaladEntry, lang: Language): string {
  if (isStart(e)) return t("saladUi.saved_start");
  const amount = formatCost(e.earned_usd ?? "0", lang);
  return e.start_day ? t("saladUi.saved_from", { amount, day: formatDay(e.start_day, lang) }) : t("saladUi.saved", { amount });
}

function Machines({ machines, onEnd, onRemove }: {
  machines: SaladMachine[]; onEnd?: (m: SaladMachine) => void; onRemove?: (m: SaladMachine) => void;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  return (
    <Table.ScrollContainer minWidth={520}>
      <Table verticalSpacing="xs" aria-label={t("saladUi.machines")}>
        <Table.Thead><Table.Tr>
          <Table.Th>{t("saladUi.machine")}</Table.Th>
          <Table.Th>{t("common.since")}</Table.Th>
          <Table.Th>{t("saladUi.state")}</Table.Th>
          <Table.Th>{t("saladUi.rate")}</Table.Th>
          {onEnd && <Table.Th />}
        </Table.Tr></Table.Thead>
        <Table.Tbody>
          {machines.map((m) => (
            <Table.Tr key={m.device_id}>
              <Table.Td>
                <Text size="sm" fw={600} dir="auto">{m.name}</Text>
                <Text size="xs" c="dimmed"><bdi>{[m.model, m.salad_machine_id].filter(Boolean).join(" · ")}</bdi></Text>
              </Table.Td>
              <Table.Td>{formatDay(m.since, lang)}</Table.Td>
              <Table.Td>{m.state ? <StatusDot state={m.state} /> : t("common.none")}</Table.Td>
              <Table.Td><span className="gp-num">{m.rate_per_hour === null ? "—" : formatMoney(m.rate_per_hour, lang, 3)}</span></Table.Td>
              {onEnd && (
                <Table.Td ta="end">
                  <Button size="compact-sm" variant="subtle" color="bad" aria-label={t("saladUi.end_title", { name: m.name })} onClick={() => onEnd(m)}>
                    {t("saladUi.end")}
                  </Button>
                  {onRemove && (
                    <Button size="compact-sm" variant="subtle" color="gray" aria-label={t("saladUi.remove_title", { name: m.name })} onClick={() => onRemove(m)}>
                      {t("saladUi.remove")}
                    </Button>
                  )}
                </Table.Td>
              )}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

/** Every figure entered, newest first; a voided one stays, greyed, with its reason. */
function Entries({ entries, onVoid }: { entries: SaladEntry[]; onVoid?: (e: SaladEntry) => void }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const earned = (e: SaladEntry) => {
    if (e.voided_at) return t("saladUi.voided", { reason: voidReason(e.void_reason, t) });
    return isStart(e) ? t("saladUi.start_point") : <span className="gp-num">{formatCost(e.earned_usd ?? "0", lang)}</span>;
  };
  return (
    <Table.ScrollContainer minWidth={600} maxHeight={340} mt="md">
      <Table verticalSpacing="xs" stickyHeader aria-label={t("saladUi.entries")}>
        <Table.Thead><Table.Tr>
          <Table.Th>{t("saladUi.time")}</Table.Th>
          <Table.Th>{t("saladUi.scope")}</Table.Th>
          <Table.Th>{t("saladUi.lifetime")}</Table.Th>
          <Table.Th>{t("saladUi.earned")}</Table.Th>
          <Table.Th>{t("saladUi.by")}</Table.Th>
          {onVoid && <Table.Th />}
        </Table.Tr></Table.Thead>
        <Table.Tbody>
          {entries.map((e) => (
            <Table.Tr key={e.id} c={e.voided_at ? "dimmed" : undefined}>
              <Table.Td>{formatDateTime(e.at, lang)}</Table.Td>
              <Table.Td dir="auto">{e.scope_device_id === null ? t("saladUi.all") : e.scope_name}</Table.Td>
              <Table.Td><Text span size="sm" className="gp-num" td={e.voided_at ? "line-through" : undefined}>{formatMoney(e.lifetime_usd, lang)}</Text></Table.Td>
              <Table.Td>{earned(e)}</Table.Td>
              <Table.Td dir="auto">{e.created_by ?? t("common.none")}</Table.Td>
              {onVoid && (
                <Table.Td ta="end">
                  {!e.voided_at && (
                    <Button size="compact-sm" variant="subtle" color="bad" onClick={() => onVoid(e)}
                      aria-label={t("saladUi.void_title", { amount: formatMoney(e.lifetime_usd, lang) })}>{t("saladUi.void")}</Button>
                  )}
                </Table.Td>
              )}
            </Table.Tr>
          ))}
        </Table.Tbody>
      </Table>
    </Table.ScrollContainer>
  );
}

function AddMachine({ taken, onClose }: { taken: SaladMachine[]; onClose: () => void }) {
  const { t } = useTranslation();
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false) });
  const [device, setDevice] = useState<string | null>(null);
  const [from, setFrom] = useState(today());
  const [own, setOwn] = useState("");
  const [missing, setMissing] = useState(false);
  const save = useChange(() => saladApi.addMachine({ device_id: Number(device), from_day: from, salad_machine_id: optional(own) }), onClose);
  const free = (devices.data ?? []).filter((d) => d.device_type === "gpu_rig" && !d.archived_at && !taken.some((m) => m.device_id === d.id));
  return (
    <FormModal title={t("saladUi.add_machine")} opened onClose={onClose} busy={save.isPending}
      error={save.error ? refusal(t, save.error) : devices.error ? errorMessage(t, devices.error) : null}
      onSubmit={() => (device && from ? save.mutate() : setMissing(true))}>
      <Select label={t("saladUi.machine")} value={device} onChange={setDevice} searchable error={missing && !device ? t("common.required") : undefined}
        data={free.map((d) => ({ value: String(d.id), label: d.name }))} nothingFoundMessage={t("saladUi.no_free")} />
      <TextInput type="date" label={t("saladUi.from_day")} value={from} max={today()} dir="ltr" onChange={(e) => setFrom(e.currentTarget.value)}
        error={missing && !from ? t("common.required") : undefined} />
      <TextInput label={t("saladUi.salad_id")} value={own} dir="ltr" maxLength={128} onChange={(e) => setOwn(e.currentTarget.value)} />
    </FormModal>
  );
}

function EndMachine({ machine, onClose }: { machine: SaladMachine; onClose: () => void }) {
  const { t } = useTranslation();
  const [day, setDay] = useState(today());
  const save = useChange(() => saladApi.endMachine(machine.device_id, day), onClose);
  return (
    <FormModal title={t("saladUi.end_title", { name: machine.name })} opened onClose={onClose} busy={save.isPending}
      error={save.error ? refusal(t, save.error) : null} submitLabel={t("saladUi.end_submit")} onSubmit={() => { if (day) save.mutate(); }}>
      <TextInput type="date" label={t("saladUi.to_day")} value={day} min={machine.since} max={today()} dir="ltr"
        onChange={(e) => setDay(e.currentTarget.value)} error={day ? undefined : t("common.required")} />
    </FormModal>
  );
}

/** For a machine marked by mistake. With money already on it the server refuses, and says why here. */
function RemoveMachine({ machine, onClose }: { machine: SaladMachine; onClose: () => void }) {
  const { t } = useTranslation();
  const save = useChange(() => saladApi.removeMachine(machine.device_id), onClose);
  return (
    <FormModal title={t("saladUi.remove_title", { name: machine.name })} opened onClose={onClose} busy={save.isPending}
      error={save.error ? refusal(t, save.error) : null} submitLabel={t("saladUi.remove")} onSubmit={() => save.mutate()}>
      <Text size="sm">{t("saladUi.remove_hint")}</Text>
    </FormModal>
  );
}

type Field = "amount" | "scope" | "at" | "start";
/** The field each refusal is about; one that names none shows on top of the form. */
const FIELD: Record<string, Field> = {
  lifetime_negative: "amount", lifetime_too_large: "amount", lifetime_too_many_decimals: "amount", lifetime_invalid: "amount",
  lower_than_previous: "amount", higher_than_next: "amount", account_below_machines: "amount",
  not_a_salad_machine: "scope", device_not_found: "scope", no_salad_machine: "scope", no_salad_time: "scope",
  at_needs_timezone: "at", at_in_future: "at", entry_exists_at: "at", before_first_entry: "at",
  start_day_only_first: "start", start_day_after_at: "start",
};
const ALL = "all";

/** "$1,234.50" as Salad writes it is 1234.50 (thousands groups first); then Arabic digits and a lone
 *  decimal comma ("12,5") are read as elsewhere. */
const plainAmount = (text: string) => {
  const v = text.trim().replace(/^\$\s*/, "");
  return normalizeAmount(/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(v) ? v.replace(/,/g, "") : v);
};

/** What an entry may be for, besides the whole account: the machines on Salad, then the stopped ones,
 *  whose last figure is often read after they stop (the server takes it for a time they were on Salad). */
function entryMachines(data: SaladOverview, t: TFunction, lang: Language): { value: string; label: string }[] {
  const running = data.machines.filter((m) => !m.until);
  const stopped = data.machines.filter((m) => m.until).sort((a, b) => b.until!.localeCompare(a.until!));
  const out = new Map<string, string>(); // once each, even when it came and went more than once
  for (const m of [...running, ...stopped]) {
    if (out.has(String(m.device_id))) continue;
    out.set(String(m.device_id), m.until ? `${m.name} · ${t("saladUi.stopped_on", { day: formatDay(m.until, lang) })}` : m.name);
  }
  return [...out].map(([value, label]) => ({ value, label }));
}

/** «إدخال إجمالي الأرباح»: Salad's lifetime figure, for the account or one machine. What it adds is the
 *  server's answer; its refusals show beside the field they are about. */
function EnterEarnings({ data, onClose, onSaved }: { data: SaladOverview; onClose: () => void; onSaved: (e: SaladEntry) => void }) {
  const { t, i18n } = useTranslation();
  const [amount, setAmount] = useState("");
  const [scope, setScope] = useState(ALL);
  const [at, setAt] = useState(() => localNow().slice(0, 16));
  // Left as it opened, the time is "now" by the server's clock, not the minute the form was opened.
  const [timed, setTimed] = useState(false);
  const [start, setStart] = useState("");
  const [invalid, setInvalid] = useState<Field | null>(null);
  const device = scope === ALL ? null : Number(scope);
  // A start day means something only for the first figure of the account, or of that machine.
  const first = !data.entries.some((e) => !e.voided_at && e.scope_device_id === device);
  const save = useChange(() => saladApi.addEntry({
    lifetime_usd: plainAmount(amount),
    at: timed ? new Date(at).toISOString() : undefined,
    device_id: device ?? undefined,
    start_day: first ? optional(start) : undefined,
  }), onSaved);

  const code = save.error instanceof ApiError ? save.error.code : "";
  const field = FIELD[code];
  const touch = () => { setInvalid(null); save.reset(); };
  const errorOf = (f: Field) => (field === f ? refusal(t, save.error) : undefined);
  const submit = () => {
    if (!DECIMAL_RE.test(plainAmount(amount))) return setInvalid("amount");
    if (timed && Number.isNaN(Date.parse(at))) return setInvalid("at");
    setInvalid(null);
    save.mutate();
  };
  return (
    <FormModal title={t("saladUi.enter")} opened onClose={onClose} busy={save.isPending} onSubmit={submit}
      error={save.error && !(field && (field !== "start" || first)) ? refusal(t, save.error) : null}>
      <TextInput label={t("saladUi.amount")} description={t("saladUi.amount_hint")} value={amount} dir="ltr" inputMode="decimal" data-autofocus
        onChange={(e) => { setAmount(e.currentTarget.value); touch(); }}
        error={invalid === "amount" ? t("common.invalid_amount") : errorOf("amount")} />
      <Select label={t("saladUi.scope")} value={scope} allowDeselect={false} onChange={(v) => { if (v) { setScope(v); touch(); } }}
        data={[{ value: ALL, label: t("saladUi.all") }, ...entryMachines(data, t, i18n.language as Language)]}
        error={errorOf("scope")} />
      <TextInput type="datetime-local" label={t("saladUi.time")} value={at} dir="ltr"
        onChange={(e) => { setAt(e.currentTarget.value); setTimed(true); touch(); }}
        error={invalid === "at" ? t("common.required") : errorOf("at")} />
      {first && (
        <TextInput type="date" label={t("saladUi.start_day")} description={t("saladUi.start_hint")} value={start} max={today()} dir="ltr"
          onChange={(e) => { setStart(e.currentTarget.value); touch(); }} error={errorOf("start")} />
      )}
    </FormModal>
  );
}

function VoidEntry({ entry, onClose, onDone }: { entry: SaladEntry; onClose: () => void; onDone: () => void }) {
  const { t, i18n } = useTranslation();
  const [reason, setReason] = useState("");
  const [missing, setMissing] = useState(false);
  const save = useChange(() => saladApi.voidEntry(entry.id, reason.trim()), onDone);
  return (
    <FormModal title={t("saladUi.void_title", { amount: formatMoney(entry.lifetime_usd, i18n.language as Language) })} opened onClose={onClose}
      busy={save.isPending} error={save.error ? refusal(t, save.error) : null} submitLabel={t("saladUi.void_submit")} cancelLabel={t("saladUi.keep")}
      onSubmit={() => (reason.trim() ? save.mutate() : setMissing(true))}>
      <TextInput label={t("common.reason")} value={reason} maxLength={500} data-autofocus onChange={(e) => setReason(e.currentTarget.value)}
        error={missing && !reason.trim() ? t("common.required") : undefined} />
    </FormModal>
  );
}
