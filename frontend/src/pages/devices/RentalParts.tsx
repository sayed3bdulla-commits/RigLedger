import { Alert, Button, FileInput, Group, Select, Stack, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";

import { intApi, type CsvBody, type CsvPreview, type Rental } from "../../api/integrations";
import { opsApi } from "../../api/operations";
import { useAuth } from "../../auth/AuthProvider";
import { ContractTimeline, TimeLeft, useNow } from "../../components/Countdown";
import { FormModal, optional } from "../../components/FormModal";
import type { Language } from "../../i18n";
import { errorMessage, formatMoney, trimDecimal } from "../../lib/format";

/** "3 hours 20 minutes" rather than 3.33. */
export function duration(t: TFunction, start: string, end: string | null, now = Date.now()): string {
  const minutes = Math.max(0, Math.round(((end ? new Date(end).getTime() : now) - new Date(start).getTime()) / 60_000));
  if (minutes < 60) return t("rentals.d_minutes", { count: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return t("rentals.d_hours", { hours, minutes: minutes % 60 });
  return t("rentals.d_days", { days: Math.floor(hours / 24), hours: hours % 24 });
}

/** Hours between two instants, for display. An open rental counts up to now. */
export function durationHours(start: string, end: string | null, now = Date.now()): string {
  const ms = (end ? new Date(end).getTime() : now) - new Date(start).getTime();
  return (Math.max(ms, 0) / 3_600_000).toFixed(2);
}

/** The running contract: what really reaches the wallet a day, its price, and the time left. */
export function RentalNow({ rental }: { rental: Rental }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { usd_per_day: price, usd_per_hour: hourly, received_per_day_usd: received, received_hours: hours } = rental.money;
  const short = received && price ? Number(price) - Number(received) : 0;
  const now = useNow();
  return (
    <section aria-labelledby="now-heading">
      <Title order={2} id="now-heading" mb="sm">{t("rentals.now_title")}</Title>
      <div className="rental-card">
        <div className="rental-card-top">
          <div className="rental-card-cell">
            <Text size="sm" fw={600}>{received ? t("rentals.received_per_day") : t("rentals.now")}</Text>
            {received ? <Text className="rental-figure figure" component="div">{formatMoney(received, lang)}</Text>
              : price && <Text className="rental-figure figure" component="div">{formatMoney(price, lang)}</Text>}
            <Text size="xs" c="dimmed">
              {received && hours ? t("rentals.received_note", { hours: Math.round(Number(hours)) }) : price ? t("rentals.no_received") : t("rentals.now_no_price")}
            </Text>
            {price && received && (
              <dl className="rental-terms">
                <div><dt>{t("rentals.term_price")}</dt><dd className="figure">{formatMoney(price, lang)} <span>({t("rentals.term_hour", { amount: formatMoney(hourly ?? "0", lang, 3) })})</span></dd></div>
                {short >= 0.01 && <div><dt>{t("rentals.term_gap")}</dt><dd className="figure">{formatMoney(String(-short), lang)} <span>({Math.round((short / Number(price)) * 100)}%)</span></dd></div>}
              </dl>
            )}
          </div>
          <div className="rental-card-cell">
            {rental.expected_end_at ? <TimeLeft end={rental.expected_end_at} now={now} />
              : <Text size="sm" fw={600}>{t("rentals.no_end")}</Text>}
          </div>
        </div>
        {rental.expected_end_at && <ContractTimeline start={rental.started_at} end={rental.expected_end_at} now={now} />}
        {!rental.expected_end_at && (
          <div className="rental-card-timeline"><Text size="xs" c="dimmed">{t("rentals.running_for", { time: duration(t, rental.started_at, null) })}</Text></div>
        )}
      </div>
    </section>
  );
}

/** The rentals of this side, with the same query the whole page shares. */
export const useRentals = () => useQuery({ queryKey: ["int", "rentals"], queryFn: intApi.rentals });

/** No Clore key: nothing about rentals can be read. Shown at the top of the page. */
export function CloreKeyWarning() {
  const { t } = useTranslation();
  const status = useQuery({ queryKey: ["int", "status"], queryFn: intApi.status });
  if (!status.data || status.data.clore_key_set) return null;
  return <Alert color="warn" variant="light">{t("rentals.no_key")} <Link to="/integrations">{t("nav.integrations")}</Link></Alert>;
}

/** Rarely used: a CSV export of earnings imported. */
export function RentalTools() {
  const { t } = useTranslation();
  const { can } = useAuth();
  const [open, setOpen] = useState(false);
  if (!can("edit_operations")) return null;
  return (
    <Stack gap="xs">
      <Title order={3}>{t("devices.tools_rental")}</Title>
      <Group gap="sm">
        <Button variant="default" onClick={() => setOpen(true)}>{t("rentals.import_csv")}</Button>
      </Group>
      <CsvForm opened={open} onClose={() => setOpen(false)} />
    </Stack>
  );
}

function CsvForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false), enabled: opened });
  const [text, setText] = useState("");
  const [columns, setColumns] = useState<string[]>([]);
  const [deviceId, setDeviceId] = useState<string | null>(null);
  const [m, setM] = useState({ date: "", amount: "", currency: "", default_currency: "", fee: "", end_date: "", record_id: "" });
  const [preview, setPreview] = useState<CsvPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const body = (): CsvBody => ({
    csv_text: text, device_id: Number(deviceId), stream: "rental", platform: "clore",
    mapping: { date: m.date, amount: m.amount, currency: optional(m.currency), default_currency: optional(m.default_currency),
      fee: optional(m.fee), end_date: optional(m.end_date), record_id: optional(m.record_id) },
  });
  const onFile = async (file: File | null) => {
    setPreview(null); setDone(null); setError(null);
    if (!file) return;
    const content = await file.text();
    setText(content);
    try {
      setColumns((await intApi.csvColumns(content)).columns);
    } catch (err) { setError(errorMessage(t, err)); }
  };
  const previewM = useMutation({ mutationFn: () => intApi.csvPreview(body()), onSuccess: setPreview, onError: (e) => setError(errorMessage(t, e)) });
  const commitM = useMutation({
    mutationFn: () => intApi.csvCommit(body()),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["int"] });
      setPreview(null);
      setDone(t("rentals.csv_done", { imported: r.imported, duplicates: r.duplicates, replaced: r.estimates_replaced, no_rate: r.without_fx_rate }));
    },
    onError: (e) => setError(errorMessage(t, e)),
  });
  const ready = deviceId && m.date && m.amount && (m.currency || m.default_currency) && text;
  const col = (key: keyof typeof m, label: string, required = false) => (
    <Select label={label} value={m[key] || null} clearable={!required} data={columns} withAsterisk={required}
      onChange={(v) => { setPreview(null); setM({ ...m, [key]: v ?? "" }); }} />
  );
  return (
    <FormModal title={t("rentals.import_csv")} size="lg" opened={opened} onClose={onClose} error={error} busy={previewM.isPending || commitM.isPending}
      onSubmit={() => { setError(null); if (!ready) setError(t("common.required")); else previewM.mutate(); }}>
      <Text size="sm">{t("rentals.csv_intro")}</Text>
      <FileInput label={t("rentals.csv_file")} accept=".csv,text/csv" onChange={(f) => void onFile(f)} clearable />
      <Select label={t("rentals.device")} value={deviceId} onChange={setDeviceId} data={(devices.data ?? []).map((d) => ({ value: String(d.id), label: d.name }))} />
      {columns.length > 0 && (
        <Group grow align="flex-start">
          <Stack gap="xs">
            {col("date", t("rentals.col_date"), true)}
            {col("amount", t("rentals.col_amount"), true)}
            {col("fee", t("rentals.col_fee"))}
          </Stack>
          <Stack gap="xs">
            {col("currency", t("rentals.col_currency"))}
            <TextInput label={t("rentals.default_currency")} value={m.default_currency} dir="ltr" maxLength={32}
              onChange={(e) => setM({ ...m, default_currency: e.currentTarget.value })} />
            {col("end_date", t("rentals.col_end"))}
            {col("record_id", t("rentals.col_id"))}
          </Stack>
        </Group>
      )}
      {preview && (
        <Alert color={preview.error_count ? "bad" : "brand"} variant="light">
          <Text size="sm">{t("rentals.csv_preview", { rows: preview.new_rows, duplicates: preview.duplicates, errors: preview.error_count })}</Text>
          {Object.entries(preview.net_by_currency).map(([c, v]) => <Text key={c} size="sm" dir="ltr">{trimDecimal(v)} {c}</Text>)}
          {preview.errors.slice(0, 5).map((e) => <Text key={e.line} size="xs">{t("rentals.line")} {e.line}: {e.error}</Text>)}
          {preview.error_count === 0 && preview.new_rows > 0 && (
            <Button mt="xs" size="xs" loading={commitM.isPending} onClick={() => commitM.mutate()}>{t("rentals.csv_commit")}</Button>
          )}
        </Alert>
      )}
      {done && <Alert color="good" variant="light">{done}</Alert>}
    </FormModal>
  );
}
