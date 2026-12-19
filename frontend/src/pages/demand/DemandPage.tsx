import { Alert, Anchor, Select } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Link, useSearchParams } from "react-router-dom";

import { marketApi } from "../../api/market";
import { isModel, saladApi, type DemandModel } from "../../api/salad";
import { KpiCard } from "../../components/ui/KpiCard";
import { PageHeader } from "../../components/ui/PageHeader";
import type { Language } from "../../i18n";
import { errorMessage } from "../../lib/format";
import { BestOption } from "./BestOption";
import { DemandChart } from "./DemandChart";
import { bestOptions, clorePrice, hourMoney, powerDay, TIER_ACCENT, tierWord } from "./shared";

const nameOf = (m: DemandModel) => m.display_name?.trim() || m.name;
const toNumber = (v: string | number | null | undefined) => (v === null || v === undefined || v === "" ? null : Number(v));

/** «السوق والطلب» (`/market`), graphics cards only (the menu shows it on that side alone): what
 *  Salad and Clore pay for a card before it is switched on, its demand over time, and which of the
 *  two earns more after electricity. A card's own rental page opens from the Clore figure. */
export function DemandPage() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const [params, setParams] = useSearchParams();

  const models = useQuery({ queryKey: ["salad", "models"], queryFn: saladApi.demandModels, staleTime: 300_000 });
  const rental = useQuery({ queryKey: ["gpu-market", "rental"], queryFn: marketApi.rental, refetchInterval: 300_000 });
  // The cards' reference watts, today's tariff and Clore's fee.
  const cards = useQuery({ queryKey: ["gpu-market", "cards"], queryFn: marketApi.cards, staleTime: 300_000 });

  // The server lists our own models first, so the first one is the first card we own.
  const list = models.data ?? [];
  const model = list.find((m) => m.name === params.get("gpu")) ?? list[0] ?? null;
  const ours = list.filter((m) => m.our_model_ids.length);
  const others = list.filter((m) => !m.our_model_ids.length);
  const item = (m: DemandModel) => ({ value: m.name, label: nameOf(m) });
  const pick = (gpu: string | null) => {
    if (gpu) setParams((p) => { p.set("gpu", gpu); return p; }, { replace: true });
  };

  const rentalCard = model ? rental.data?.cards.find((c) => isModel(model, c.name)) : undefined;
  const clore = toNumber(clorePrice(rentalCard));
  const spec = model ? cards.data?.cards.find((c) => isModel(model, c.name)) : undefined;
  const watts = spec ? spec.tdp_w : null;
  const tariff = cards.data?.tariff_usd_per_kwh ?? null;
  const power = powerDay(watts, toNumber(tariff));
  // Clore's host fee: measured from our own rental when there is one, else the documented one.
  const cloreFee = toNumber(cards.data?.fee_percent);
  const choice = bestOptions({ saladHour: toNumber(model?.avg), cloreHour: clore, cloreFee, powerDay: power });

  const demand = model?.demand_pct === null || model === null ? null : Math.round(Number(model.demand_pct));
  const loading = models.isPending;

  return (
    <div className="dm">
      <PageHeader eyebrow={t("demandPage.eyebrow")} title={t("demandPage.title")} subtitle={t("demandPage.subtitle")}
        actions={list.length > 0 && (
          <Select aria-label={t("demandPage.model")} searchable allowDeselect={false} value={model?.name ?? null} onChange={pick}
            nothingFoundMessage={t("demandPage.no_match")} className="dm-model" maxDropdownHeight={320}
            data={ours.length ? [
              { group: t("demandPage.ours"), items: ours.map(item) },
              { group: t("demandPage.others"), items: others.map(item) },
            ] : others.map(item)} />
        )} />

      {models.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, models.error)}</Alert>}
      {cards.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, cards.error)}</Alert>}
      {models.data && !list.length && <Alert color="warn" variant="light">{t("demandPage.no_models")}</Alert>}

      {(loading || model) && (
        <>
          <div className="gp-kpis dm-kpis">
            <KpiCard label={t("demandPage.kpi.avg")} value={hourMoney(model?.avg, lang)} sub={t("demandPage.per_hour")} accent="violet" loading={loading} />
            <KpiCard label={t("demandPage.kpi.top25")} value={hourMoney(model?.top25, lang)} sub={t("demandPage.per_hour")} accent="violet" loading={loading} />
            <KpiCard label={t("demandPage.kpi.demand")} value={demand === null ? "—" : `${demand}/100`} loading={loading}
              sub={tierWord(t, model?.tier)} accent={(model?.tier && TIER_ACCENT[model.tier]) || "none"} />
            <KpiCard label={t("demandPage.kpi.clore")} value={hourMoney(clore, lang)} accent="blue" loading={loading || rental.isPending}
              sub={clore !== null ? t("demandPage.per_hour") : t(rental.error ? "demandPage.kpi.not_read" : "demandPage.kpi.no_clore")}>
              {rentalCard && (
                <Anchor component={Link} to={`/market/${encodeURIComponent(rentalCard.key)}`} size="xs" fw={600} className="dm-details">
                  {t("demandPage.kpi.details")}
                </Anchor>
              )}
            </KpiCard>
          </div>

          {model && (
            <div className="dm-row">
              <DemandChart gpu={model.name} name={nameOf(model)} />
              <BestOption {...choice} cloreFee={cloreFee} power={power} watts={watts} price={tariff} cardsFailed={!!cards.error}
                loading={loading || rental.isPending || cards.isPending} />
            </div>
          )}
        </>
      )}
    </div>
  );
}
