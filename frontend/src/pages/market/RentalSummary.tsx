import { SegmentedControl, Group, Table, Text, Title } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { marketApi } from "../../api/market";
import { ErrorAlert } from "../../components/ui/ErrorAlert";
import type { Language } from "../../i18n";
import { currencyCode, localIsUsd } from "../../lib/panel";
import { type Currency, HOUR_PRESETS, NAMES, pricer } from "./RentalPrices";

/** One card's rental price at the top of its page: typical, lowest, how many platforms, what
 * common durations cost, and every platform's price an hour, a day and a month. */
export function RentalSummary({ cardKey }: { cardKey: string }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const q = useQuery({ queryKey: ["gpu-market", "rental"], queryFn: marketApi.rental });
  const [currency, setCurrency] = useState<Currency>("USD");
  const card = q.data?.cards.find((c) => c.key === cardKey);
  // Said, not hidden: without it the rental prices would just be missing from the page.
  if (q.error) return <ErrorAlert error={q.error} title={t("machinesUi.rental_failed")} />;
  if (!card) return null;
  const rate = q.data?.usd_per_local ? Number(q.data.usd_per_local) : null;
  const m = pricer(currency, rate, lang);
  const typical = Number(card.typical), lowest = Number(card.lowest);
  return (
    <section aria-labelledby="rent-summary-title" className="rent-summary">
      <Group justify="space-between" align="flex-end" mb="sm" wrap="wrap" gap="sm">
        <Title order={2} id="rent-summary-title">{t("rent.summary_title")}</Title>
        {rate !== null && !localIsUsd() && (
          <SegmentedControl size="sm" aria-label={t("rent.currency")} value={currency} onChange={(v) => setCurrency(v as Currency)}
            data={[{ value: "USD", label: "USD" }, { value: "LOCAL", label: currencyCode("LOCAL") }]} />
        )}
      </Group>
      <div className="rent-facts">
        <div className="rent-panel"><Text className="rent-label">{t("rent.typical_hour")}</Text><Text className="rent-fact figure">{m.hour(typical)}</Text></div>
        <div className="rent-panel"><Text className="rent-label rent-good">{t("rent.lowest_hour")}</Text><Text className="rent-fact figure rent-good">{m.hour(lowest)}</Text><Text size="xs" c="dimmed">{NAMES[card.lowest_platform]}</Text></div>
        <div className="rent-panel"><Text className="rent-label">{t("rent.platforms_n")}</Text><Text className="rent-fact figure">{card.platforms.length}</Text></div>
      </div>
      <div className="rent-two">
        <Table.ScrollContainer minWidth={300}>
          <Table verticalSpacing={6} aria-label={t("rent.preview")}>
            <Table.Thead><Table.Tr><Table.Th>{t("rent.duration")}</Table.Th><Table.Th className="rent-num">{t("rent.typical_short")}</Table.Th><Table.Th className="rent-num">{t("rent.lowest_short")}</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>
              {HOUR_PRESETS.map((h) => (
                <Table.Tr key={h}>
                  <Table.Td>{t(`rent.preset_${h}`)} <Text span size="xs" c="dimmed">({h})</Text></Table.Td>
                  <Table.Td className="rent-num figure">{h === 1 ? m.hour(typical) : m.total(typical, h)}</Table.Td>
                  <Table.Td className="rent-num figure rent-good">{h === 1 ? m.hour(lowest) : m.total(lowest, h)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        <Table.ScrollContainer minWidth={360}>
          <Table verticalSpacing={6} aria-label={t("rent.all_platforms")}>
            <Table.Thead><Table.Tr><Table.Th>{t("rent.platform")}</Table.Th><Table.Th className="rent-num">{t("rent.hour")}</Table.Th><Table.Th className="rent-num">{t("rent.day")}</Table.Th><Table.Th className="rent-num">{t("rent.month")}</Table.Th></Table.Tr></Table.Thead>
            <Table.Tbody>
              {card.platforms.map((p, i) => (
                <Table.Tr key={p.platform} className={i === 0 ? "rent-best" : undefined}>
                  <Table.Td fw={600}>{NAMES[p.platform]}</Table.Td>
                  <Table.Td className="rent-num figure">{m.hour(Number(p.median))}</Table.Td>
                  <Table.Td className="rent-num figure">{m.total(Number(p.median), 24)}</Table.Td>
                  <Table.Td className="rent-num figure">{m.total(Number(p.median), 720)}</Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      </div>
    </section>
  );
}
