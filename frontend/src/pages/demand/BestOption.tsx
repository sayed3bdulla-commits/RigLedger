import { Badge, Skeleton } from "@mantine/core";
import { useTranslation } from "react-i18next";

import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { formatMoney, kwhUnit, ltr } from "../../lib/format";
import { dayMoney, isLossDay, type Option, type OptionKey } from "./shared";

/** «أفضل خيار لهذا الكرت»: Salad and Clore side by side for one card, a day and 30 days, after
 *  electricity (before it under each figure); the higher marked «الأفضل الآن». Estimates, so the
 *  panel carries the project's mark: the word «تقديري» (its hint line) and the hatched edge. The
 *  electricity is the card's published power at today's tariff. */
export function BestOption({ options, best, allLose, cloreFee, power, watts, price, cardsFailed = false, loading }: {
  options: Option[]; best: OptionKey | null; allLose: boolean;
  /** Clore's host fee in percent, already off its figures; null when it isn't known. */
  cloreFee: number | null;
  power: number | null; watts: number | null; price: string | null;
  /** The cards' watts and the tariff couldn't be read: say so rather than "not known". */
  cardsFailed?: boolean;
  loading?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const cell = (net: number | null, gross: number | null) => (
    <>
      <b className="gp-num" data-negative={isLossDay(net) || undefined}>{dayMoney(net, lang)}</b>
      <small>{t("demandPage.best.before", { amount: dayMoney(gross, lang) })}</small>
    </>
  );
  return (
    <Panel title={t("demandPage.best.title")} hint={t("demandPage.best.hint")} className="dm-best">
      {loading ? <Skeleton height={120} radius="md" /> : (
        <table className="gp-table dm-best-table" aria-label={t("demandPage.best.title")}>
          <thead>
            <tr><th>{t("demandPage.best.option")}</th><th>{t("demandPage.best.day")}</th><th>{t("demandPage.best.month")}</th></tr>
          </thead>
          <tbody>
            {options.map((o) => (
              <tr key={o.key} data-best={o.key === best || undefined} aria-label={t(`demandPage.best.${o.key}`)}>
                <td>
                  <span className="dm-best-name">{t(`demandPage.best.${o.key}`)}</span>
                  {o.key === best && <Badge size="xs" variant="light" color="good" className="dm-best-badge">{t("demandPage.best.best")}</Badge>}
                  {o.key === "clore" && o.grossDay !== null && (
                    <small>{cloreFee === null ? t("demandPage.best.before_fee") : t("demandPage.best.after_fee", { percent: ltr(`${cloreFee}%`) })}</small>
                  )}
                </td>
                <td>{cell(o.netDay, o.grossDay)}</td>
                <td>{cell(o.net30, o.gross30)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {!loading && allLose && <p className="dm-loss">{t("demandPage.best.all_lose")}</p>}
      <p className="gp-hint dm-power">
        {cardsFailed ? t("demandPage.best.cards_failed")
          : power === null || watts === null || price === null ? t("demandPage.best.no_power")
          : t("demandPage.best.power", {
            amount: dayMoney(power, lang), watts: ltr(String(watts)),
            price: ltr(`${formatMoney(price, lang, 4)}/${kwhUnit(lang)}`),
          })}
      </p>
    </Panel>
  );
}
