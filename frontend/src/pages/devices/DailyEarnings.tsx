import { Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";

import { intApi } from "../../api/integrations";
import type { EarningBasis } from "../../api/project";
import type { Language } from "../../i18n";
import { REFRESH_MS } from "../../lib/figures";
import { formatMoney } from "../../lib/format";

export function useEarnings() {
  return useQuery({ queryKey: ["int", "earnings"], queryFn: intApi.earnings, refetchInterval: REFRESH_MS });
}

/** A day's earnings with where the figure comes from, for a line under a machine's name. */
export function PerDayLine({ usd, basis, days, lead }: { usd: string | null | undefined; basis: EarningBasis | null | undefined; days?: number | null; lead?: string }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  if (!usd || !basis) return null;
  return (
    <Text size="sm" title={t(`mining.basis_${basis}`, { count: days ?? 0 })}>
      {lead ? `${lead} ` : ""}<b className="figure">{formatMoney(usd, lang)}</b> {t("mining.per_day")}
      <Text span size="xs" c="dimmed"> ({t(`mining.basis_${basis}`, { count: days ?? 0 })})</Text>
    </Text>
  );
}
