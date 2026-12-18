import { Alert, Button, Loader, Modal, Skeleton } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { EarningsData } from "../../api/earnings";
import { projectApi } from "../../api/project";
import { useAuth } from "../../auth/AuthProvider";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { errorMessage, formatMoney, kwhUnit, ltr, trimDecimal } from "../../lib/format";
import type { Section } from "../../section";
import { BillPanel } from "../electricity/BillPanel";
import { formatNumber } from "./shared";

/** «الكهرباء هذا الشهر»: the month's kWh and cost (of the page's machines) and what is still due on
 *  the bill, in one slim strip; the bill is the whole side's, and says so while some machines are
 *  picked. «إدخال فاتورة» opens the existing bill panel (each project's bill, its payments and the
 *  real bills) for whoever may enter one today (manage_partners). */
export function ElectricityCard({ data, section, filtered = false }: {
  data: EarningsData["electricity"] | undefined; section: Section;
  /** Only some machines are shown. */
  filtered?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const manage = useAuth().can("manage_partners");
  const [open, setOpen] = useState(false);
  const owed = data ? Number(data.bill_due) >= 0.005 : false;

  return (
    <Panel eyebrow={t("earningsPage.elec.eyebrow")} title={t("earningsPage.elec.title")} className="earn-elec"
      hint={data && (data.tariff_usd_per_kwh
        ? t("earningsPage.elec.tariff", { price: ltr(`$${trimDecimal(data.tariff_usd_per_kwh)}`), unit: kwhUnit(lang) })
        : t("earningsPage.elec.no_tariff"))}
      actions={manage && <Button size="xs" variant="default" onClick={() => setOpen(true)}>{t("earningsPage.elec.enter")}</Button>}>
      {!data ? <Skeleton height={44} radius="md" /> : (
        <dl className="earn-elec-facts">
          <div><dt>{t("earningsPage.elec.kwh")}</dt><dd>{ltr(`${formatNumber(data.month_kwh, lang, 1)} ${kwhUnit(lang)}`)}</dd></div>
          <div><dt>{t("earningsPage.elec.cost")}</dt><dd><span className="gp-num">{formatMoney(data.month_cost, lang)}</span></dd></div>
          <div><dt>{filtered && data.side_wide ? t("earningsPage.elec.due_side") : t("earningsPage.elec.due")}</dt><dd data-owed={owed || undefined}><span className="gp-num">{formatMoney(data.bill_due, lang)}</span></dd></div>
        </dl>
      )}
      {open && <BillModal section={section} onClose={() => setOpen(false)} />}
    </Panel>
  );
}

/** The bill panel needs the electricity overview: read (with the key the settings tab uses) only
 *  while the window is open. */
function BillModal({ section, onClose }: { section: Section; onClose: () => void }) {
  const { t } = useTranslation();
  const small = useMediaQuery("(max-width: 48em)") ?? false;
  const overview = useQuery({
    queryKey: ["ops", "electricity-overview", section, 30], queryFn: () => projectApi.electricityOverview(section, 30),
  });
  return (
    <Modal opened onClose={onClose} centered size="60rem" fullScreen={small} title={t("earningsPage.elec.modal")}
      closeButtonProps={{ "aria-label": t("common.close") }}>
      {overview.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, overview.error)}</Alert>}
      {overview.isPending && <Loader size="sm" />}
      {overview.data && <BillPanel data={overview.data} />}
    </Modal>
  );
}
