import { Alert, Modal } from "@mantine/core";
import { useMediaQuery } from "@mantine/hooks";
import { useQuery } from "@tanstack/react-query";
import { useId, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import type { HomeView } from "../../api/home";
import { intApi, type DeviceNow } from "../../api/integrations";
import { useAuth } from "../../auth/AuthProvider";
import type { Language } from "../../i18n";
import { errorMessage, formatDateTime, formatMoney } from "../../lib/format";
import type { Section } from "../../section";
import { ArchiveButton, EditIpButton, NewCodeButton } from "./AddMachine";
import "./machine.css";
import { NowPill } from "./NowPill";
import { MachineMining, useMinesSomewhere } from "./MiningParts";
import { MachineReadings, ReadingState } from "./Readings";
import { RentalNow } from "./RentalParts";

/** A part of the window: a small heading, something on its far side, then the part. */
function WindowSection({ title, aside, children }: { title: ReactNode; aside?: ReactNode; children: ReactNode }) {
  const id = useId();
  return (
    <section className="mw-section" aria-labelledby={id}>
      <div className="mw-section-head">
        <h3 className="mw-section-title" id={id}>{title}</h3>
        {aside && <div className="mw-section-aside">{aside}</div>}
      </div>
      {children}
    </section>
  );
}

/** One machine's window, opened from its row: what it does now and earns a day, then its rental,
 *  its mining and its readings, each only when it applies. The records that were here left the
 *  window (the owner, round 4); the one action back is the machine's own connection, for an admin: a
 *  new code for a graphics machine, the local address of an ASIC (round 5). Wide in the middle of
 *  the screen; the whole screen on a phone. */
export function MachineModal({ device, data, section, onClose }: {
  device: DeviceNow | null; data: HomeView | undefined; section: Section; onClose: () => void;
}) {
  const { t } = useTranslation();
  const small = useMediaQuery("(max-width: 48em)") ?? false;
  return (
    <Modal opened={device !== null} onClose={onClose} centered size="72rem" padding="lg" fullScreen={small}
      title={device?.name} classNames={{ content: "mw", title: "mw-title" }} closeButtonProps={{ "aria-label": t("common.close") }}>
      {device && <MachineDetails d={device} data={data} section={section} />}
    </Modal>
  );
}

function MachineDetails({ d, data, section }: { d: DeviceNow; data: HomeView | undefined; section: Section }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const gpu = section === "gpu";
  const admin = useAuth().can("admin");
  // The same queries the page uses; none of them adds a poll.
  const rentals = useQuery({ queryKey: ["int", "rentals"], queryFn: intApi.rentals, enabled: gpu });
  // An ASIC is read at its local address: the same list its mining part reads.
  const machines = useQuery({ queryKey: ["int", "machines"], queryFn: intApi.machines, enabled: !gpu });
  const ip = gpu ? null : machines.data?.machines.find((m) => m.device_id === d.id)?.ip ?? null;
  const mines = useMinesSomewhere(d.id, section);
  const active = gpu ? rentals.data?.rentals.find((r) => r.status === "active" && r.device_id === d.id) : undefined;
  const perDay = data?.machine_per_day?.[String(d.id)];
  // Said, not hidden: without these the rental and the address below would just be missing.
  const failed = (gpu ? rentals.error : machines.error) ?? null;
  // Cards are a graphics machine's only: an ASIC never lists any (the owner, round 5).
  const cards = !gpu ? [] : d.cards?.length ? d.cards : d.gpus.map((g) => g.name).filter((n): n is string => !!n);

  return (
    <div className="mw-body">
      {failed && <Alert color="bad" variant="light" role="alert">{t("machinesUi.details_failed", { reason: errorMessage(t, failed) })}</Alert>}
      {admin && <div className="mw-actions">{gpu && <NewCodeButton deviceId={d.id} name={d.name} />}<ArchiveButton deviceId={d.id} name={d.name} /></div>}
      <dl className="mw-summary">
        <div className="mw-fact">
          <dt>{t("earningsPage.machine.now")}</dt>
          <dd><NowPill d={d} modes={data?.machine_modes} /></dd>
        </div>
        <div className="mw-fact" data-money>
          <dt>{t("devices.col_per_day")}</dt>
          <dd className="gp-num">{perDay ? formatMoney(perDay, lang) : "—"}</dd>
        </div>
        {cards.length > 0 && (
          <div className="mw-fact">
            <dt>{t("earningsPage.machine.cards", { count: cards.length })}</dt>
            <dd className="mw-cards" dir="ltr">{cards.join(" · ")}</dd>
          </div>
        )}
        {!gpu && (
          <div className="mw-fact">
            <dt>{t("earningsPage.machine.ip")}</dt>
            <dd className="mw-small">
              <span dir="ltr">{ip ?? "—"}</span>
              {admin && <div><EditIpButton deviceId={d.id} name={d.name} current={ip} /></div>}
            </dd>
          </div>
        )}
        <div className="mw-fact">
          <dt>{t("earningsPage.machine.read_at")}</dt>
          <dd className="mw-small">{d.telemetry_at ? formatDateTime(d.telemetry_at, lang) : "—"}</dd>
        </div>
      </dl>
      {active && <div className="mw-rental"><RentalNow rental={active} /></div>}
      {mines && <WindowSection title={t("devices.section_mining")}><MachineMining deviceId={d.id} section={section} /></WindowSection>}
      <WindowSection title={t("devices.section_readings")} aside={<ReadingState d={d} />}><MachineReadings d={d} /></WindowSection>
    </div>
  );
}
