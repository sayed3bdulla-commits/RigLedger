import { Accordion, Stack } from "@mantine/core";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import type { DeviceNow } from "../../api/integrations";
import { Panel } from "../../components/ui/Panel";
import type { Section } from "../../section";
import { AlertsPanel } from "../devices/AlertsPanel";
import { AsicCoinSales } from "../devices/CoinSales";
import { ArchivedMachines } from "../devices/DeviceRecord";
import { ManualIncomeBlock, useMiningAccounts } from "../devices/MiningParts";
import { RentalTools } from "../devices/RentalParts";

/** «سجلات وأدوات», at the bottom and folded: on the ASIC side the sales of its coins, and the
 *  rarely used tools (a CSV of earnings, income entered by hand, archived machines, and the alerts
 *  with their rules while none is open above). A part is drawn, and reads its data, only while open.
 *  The pool accounts and the Clore records left this page (the owner, round 3: they repeated what
 *  the figures and each machine's window already show). */
export function RecordsAndTools({ section, devices, alertsAbove }: {
  section: Section; devices: DeviceNow[] | undefined; alertsAbove: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState<string[]>([]);
  const gpu = section === "gpu";
  const shown = (part: string) => open.includes(part);

  return (
    <Panel title={t("earningsPage.more.title")} className="earn-more">
      <Accordion multiple value={open} onChange={setOpen} variant="separated" chevronPosition="left">
        {!gpu && (
          <Accordion.Item value="sales">
            <Accordion.Control>{t("earningsPage.more.sales")}</Accordion.Control>
            <Accordion.Panel>{shown("sales") && <AsicCoinSales />}</Accordion.Panel>
          </Accordion.Item>
        )}
        <Accordion.Item value="tools">
          <Accordion.Control>{t("earningsPage.more.tools")}</Accordion.Control>
          <Accordion.Panel>
            {shown("tools") && (
              <Stack gap="lg">
                {gpu ? <RentalTools /> : <ManualIncome />}
                <ArchivedMachines />
                {!alertsAbove && <AlertsPanel devices={devices} />}
              </Stack>
            )}
          </Accordion.Panel>
        </Accordion.Item>
      </Accordion>
    </Panel>
  );
}

/** Income entered by hand for an ASIC whose pool can't be read (as the devices page had it). */
function ManualIncome() {
  const { accounts } = useMiningAccounts("asic");
  return <ManualIncomeBlock pooled={accounts.flatMap((a) => a.device_ids ?? [])} />;
}
