import { useTranslation } from "react-i18next";

import type { HomeView, SourceItem } from "../../api/home";
import type { DeviceNow } from "../../api/integrations";
import { StatusPill } from "../../components/ui/StatusPill";

type Mode = SourceItem["mode"];
const MODE_TONE = { rented: "good", mining: "good", idle: "warn", stopped: "bad" } as const;
const MODE_ICON = { rented: "●", mining: "⛏", idle: "◌", stopped: "■" } as const;

/** What a machine does now. The dashboard's mode while it reports; a machine that stopped
 *  reporting is stopped, unless Clore says it is rented (a renter's job can silence the agent). */
function modeOf(d: DeviceNow, modes: HomeView["machine_modes"] | undefined): Mode | null {
  const mode = modes?.[String(d.id)];
  if (!mode) return null;
  return d.telemetry_fresh || mode === "rented" ? mode : "stopped";
}

export function NowPill({ d, modes }: { d: DeviceNow; modes: HomeView["machine_modes"] | undefined }) {
  const { t } = useTranslation();
  const mode = modeOf(d, modes);
  if (mode) return <StatusPill tone={MODE_TONE[mode]} icon={MODE_ICON[mode]} label={t(`home.mode_${mode}`)} />;
  if (d.telemetry_fresh) return <StatusPill tone="good" icon={<span className="home-dot" />} label={t("home.state_on")} />;
  return d.telemetry_at
    ? <StatusPill tone="bad" icon={<span className="home-dot" />} label={t("home.state_off")} />
    : <StatusPill tone="idle" icon={<span className="home-dot" />} label={t("home.state_never")} />;
}
