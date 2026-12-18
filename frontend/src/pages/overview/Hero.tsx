import { useTranslation } from "react-i18next";

import type { OverviewData } from "../../api/overview";
import { KpiCard } from "../../components/ui/KpiCard";
import type { Language } from "../../i18n";
import { formatDay, formatMoney, isLoss } from "../../lib/format";
import { n, percentText, shows } from "./shared";

/** The first thing read (the owner: «كم هذا الشهر، وكم باقي لاسترداد رأس المال، وكم من البداية»):
 *  this month's net, what is left of the capital, and the net from the start. Under each, what it
 *  is made of in numbers only, and the signed-in partner's own part when they are linked to one. */
export function Hero({ data, loading }: { data?: OverviewData; loading: boolean }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const money = (v: string) => formatMoney(v, lang);
  const hero = data?.hero;
  const linked = data?.me.partner_id != null;
  const parts = (p: { revenue: string; electricity: string }) =>
    t("overviewPage.hero.parts", { revenue: money(p.revenue), electricity: money(p.electricity) });
  const mine = (value: string | null | undefined, key = "overviewPage.hero.mine") =>
    linked && value != null ? <p className="ov-mine">{t(key, { value: money(value) })}</p> : null;

  // What no partner owns is inside the net but in no one's row of the table under it, so it is said.
  const unassigned = (value: string | undefined) =>
    shows(value) ? <p className="ov-since">{t("overviewPage.hero.unassigned", { value: money(value!) })}</p> : null;

  const rec = hero?.recovery;
  const capital = n(rec?.capital);
  const pct = rec?.recovered_pct == null ? null : Math.min(Math.max(n(rec.recovered_pct), 0), 100);
  const done = capital > 0 && !shows(rec?.remaining);
  // The days left at the current pace, or nothing when the pace is unknown (no recent net).
  const pace = !rec || done ? null : rec.days_left;

  return (
    <section className="gp-kpis ov-hero" aria-label={t("overviewPage.hero.label")}>
      <KpiCard hero accent="green" loading={loading} label={t("overviewPage.hero.month")}
        value={hero ? money(hero.month.net) : null} negative={isLoss(hero?.month.net)}
        sub={hero ? parts(hero.month) : undefined}>
        {unassigned(hero?.month.unassigned_net)}
        {mine(hero?.month.mine)}
      </KpiCard>

      <KpiCard hero accent="violet" loading={loading} label={t("overviewPage.hero.recovery")}
        value={rec && capital > 0 ? money(rec.remaining) : null}
        sub={rec && capital <= 0 ? t("overviewPage.hero.no_capital") : undefined}>
        {rec && capital > 0 && (
          <>
            {pct !== null && (
              <div className="ov-meter" role="progressbar" aria-label={t("overviewPage.hero.recovered_bar")}
                aria-valuemin={0} aria-valuemax={100} aria-valuenow={Number(pct.toFixed(1))}>
                <span style={{ inlineSize: `${pct}%` }} />
              </div>
            )}
            <p className="ov-meter-text">
              <span>{t("overviewPage.hero.recovered", { pct: percentText(pct ?? 0), capital: money(rec.capital) })}</span>
              {done && <b className="ov-good">{t("overviewPage.hero.recovered_all")}</b>}
              {pace !== null && <b>{t("overviewPage.hero.days_left", { count: pace })}</b>}
            </p>
            {rec.mine && mine(rec.mine.remaining, "overviewPage.hero.mine_left")}
          </>
        )}
      </KpiCard>

      <KpiCard hero accent="blue" loading={loading} label={t("overviewPage.hero.lifetime")}
        value={hero ? money(hero.lifetime.net) : null} negative={isLoss(hero?.lifetime.net)}
        sub={hero ? parts(hero.lifetime) : undefined}>
        {hero?.lifetime.since && <p className="ov-since">{t("overviewPage.hero.since", { day: formatDay(hero.lifetime.since, lang) })}</p>}
        {unassigned(hero?.lifetime.unassigned_net)}
        {mine(hero?.lifetime.mine)}
      </KpiCard>
    </section>
  );
}
