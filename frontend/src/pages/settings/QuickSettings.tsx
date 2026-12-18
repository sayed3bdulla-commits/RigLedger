import { Button, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { IconCircleFilled } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { opsApi, type Tariff } from "../../api/operations";
import { projectApi } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE, today } from "../../components/FormModal";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import { Panel } from "../../components/ui/Panel";
import { RangePicker } from "../../components/ui/RangePicker";
import type { Language } from "../../i18n";
import { sinceText } from "../../layout/AppLayout";
import { formatDateTime, trimDecimal } from "../../lib/format";
import { hasSubunit } from "../../lib/panel";
import { useSection } from "../../section";

/** The choices for «اعتبر الجهاز متوقفًا بعد», in minutes (the backend checks again). */
export const OFFLINE_CHOICES = [5, 10, 15, 30, 60] as const;

/** What GET /api/settings says about the background collection (read only). */
export interface Collection { auto_sync: boolean; interval_minutes: number | null; last_run_at: string | null }

/** The side's tariff in force today: the latest that starts on or before it. */
export function currentTariff(tariffs: Tariff[] | undefined, kind: "gpu" | "asic", day: string): Tariff | null {
  const mine = (tariffs ?? []).filter((x) => (x.kind ?? "gpu") === kind && x.effective_from.slice(0, 10) <= day);
  return mine.sort((a, b) => b.effective_from.localeCompare(a.effective_from))[0] ?? null;
}

function Row({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="qs-row">
      <div className="qs-label"><span>{label}</span>{hint && <small className="gp-hint">{hint}</small>}</div>
      <div className="qs-control">{children}</div>
    </div>
  );
}

/** The settings seen most, in one card like the Salad Tracker extension's: whether the data is being
 *  collected, after how long a silent machine counts as stopped, and the electricity price. */
export function QuickSettings() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const { section } = useSection();
  const qc = useQueryClient();
  const settings = useQuery({ queryKey: ["settings", "current"], queryFn: opsApi.settings });
  const tariffs = useQuery({ queryKey: ["ops", "tariffs"], queryFn: opsApi.tariffs });
  // The local currency's rate to the dollar, as the electricity tab reads it.
  const rate = useQuery({ queryKey: ["ops", "electricity-overview", section, 30], queryFn: () => projectApi.electricityOverview(section, 30) });

  const collection = settings.data?.collection as Collection | undefined;
  const offline = settings.data?.machine_offline_minutes;
  const setOffline = useMutation({
    mutationFn: (minutes: number) => opsApi.setSetting("machine_offline_minutes", minutes),
    onSuccess: () => { void qc.invalidateQueries(); notifications.show({ message: t("common.saved") }); },
  });

  // The price in the unit the panel already shows: the local currency's thousandths (fils) per kWh,
  // the currency itself where it has none, dollars when no rate is known yet.
  const peg = rate.data?.bhd_usd ? Number(rate.data.bhd_usd) : null;
  const sub = hasSubunit();
  const scale = peg ? (sub ? 1000 : 1) / peg : 1;
  const unit = !peg ? t("settings.quick.unit_usd") : t(sub ? "settings.quick.unit_sub" : "settings.quick.unit_lc");
  const day = today();
  const now = currentTariff(tariffs.data, section, day);
  const shown = now ? trimDecimal((Number(now.usd_per_kwh) * scale).toFixed(sub && peg ? 3 : 6)) : "";
  const [price, setPrice] = useState<string | null>(null);
  const value = price ?? shown;
  const changed = price !== null && price !== shown;
  const bad = value !== "" && !DECIMAL_RE.test(value);
  const savePrice = useMutation({
    // A new tariff from today, so the days before keep theirs; one that already starts today is put right.
    mutationFn: () => {
      const usd = (Number(value) / scale).toFixed(8);
      return now && now.effective_from.slice(0, 10) === day
        ? opsApi.changeTariff(now.id, usd)
        : opsApi.addTariff({ kind: section, effective_from: day, usd_per_kwh: usd });
    },
    onSuccess: () => { setPrice(null); void qc.invalidateQueries(); notifications.show({ message: t("common.saved") }); },
  });
  const submit = (e: FormEvent) => { e.preventDefault(); if (changed && !bad && value !== "") savePrice.mutate(); };

  const on = collection?.auto_sync ?? false;
  const last = collection?.last_run_at ?? null;
  return (
    <Panel className="qs" title={t("settings.quick.title")}>
      <ErrorAlert error={settings.error ?? setOffline.error ?? savePrice.error} />
      <div className="qs-rows">
        <Row label={t("settings.quick.collection")}
          hint={last ? <span title={formatDateTime(last, lang)}>{t("settings.quick.last_run", { when: sinceText(last, Date.now(), lang, t("header.just_now")) })}</span> : collection ? t("settings.quick.never") : null}>
          {collection && (
            <span className="qs-badge" data-on={on || undefined}>
              <IconCircleFilled size={8} aria-hidden />
              {on ? t("settings.quick.always_on") : t("settings.quick.off")}
              {on && collection.interval_minutes ? <span className="qs-badge-sub">{t("settings.quick.every", { count: collection.interval_minutes })}</span> : null}
            </span>
          )}
        </Row>

        <Row label={t("settings.quick.offline_after")} hint={t("settings.quick.offline_hint")}>
          <RangePicker label={t("settings.quick.offline_after")} value={offline == null ? "" : String(offline)}
            onChange={(v) => { if (!setOffline.isPending) setOffline.mutate(Number(v)); }}
            options={OFFLINE_CHOICES.map((m) => ({
              value: String(m), label: t("settings.quick.minutes_short", { count: m }),
              disabled: !can("admin") || offline == null,
            }))} />
        </Row>

        <Row label={t("settings.quick.price")} hint={t("settings.quick.price_hint")}>
          <form className="qs-price" onSubmit={submit}>
            <TextInput size="sm" w={150} dir="ltr" inputMode="decimal" aria-label={t("settings.quick.price")}
              disabled={!can("edit_operations") || tariffs.isPending} value={value} placeholder="0"
              error={bad ? t("common.invalid_amount") : undefined}
              rightSection={<span className="qs-unit">{unit}</span>} rightSectionWidth={unit.length > 12 ? 104 : 84}
              onChange={(e) => setPrice(e.currentTarget.value.trim())} />
            {changed && can("edit_operations") && (
              <Button type="submit" size="sm" loading={savePrice.isPending} disabled={bad || value === ""}>{t("common.save")}</Button>
            )}
          </form>
        </Row>
      </div>
    </Panel>
  );
}
