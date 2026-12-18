import { Alert, Badge, SimpleGrid, Stack, Text } from "@mantine/core";
import { useTranslation } from "react-i18next";

import type { DeviceNow } from "../../api/integrations";
import { useTempLimit } from "./AlertsPanel";
import { GpuGauge, RigHistory } from "./RigGauges";

/** What the machine's agent says it is doing: on the far side of the readings' heading. */
export function ReadingState({ d }: { d: DeviceNow }) {
  const { t } = useTranslation();
  return (
    <Badge variant="light" color={d.online === false ? "bad" : d.state === "unknown" ? "gray" : "brand"}>
      {t(`monitoring.state_${d.online === false ? "offline" : d.state}`)}
    </Badge>
  );
}

/** One machine's readings, moved from the monitoring page: each card's temperature, fan, load and
 *  power as a tile, and the last day's history. When it was read is in the window's summary. */
export function MachineReadings({ d }: { d: DeviceNow }) {
  const { t } = useTranslation();
  const limit = useTempLimit();
  return (
    <Stack gap="md">
      {d.gpus.length === 0 ? (
        <Text size="sm" c="dimmed" className="mw-empty">
          {d.device_type === "asic" ? t("monitoring.machine_waiting") : d.agent_configured ? t("monitoring.waiting") : t("earningsPage.machine.no_readings")}
        </Text>
      ) : (
        <>
          {!d.telemetry_fresh && <Alert color="warn" variant="light">{t("monitoring.stale")}</Alert>}
          <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="md" className="mw-gauges">
            {d.gpus.map((g) => <GpuGauge key={g.index} gpu={g} limit={limit} rated={d.gpus.length === 1 ? d.rated_power_w : null} />)}
          </SimpleGrid>
          <RigHistory deviceId={d.id} />
        </>
      )}
    </Stack>
  );
}
