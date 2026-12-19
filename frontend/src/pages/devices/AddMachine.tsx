import { Alert, Badge, Button, Group, Loader, Modal, SegmentedControl, Text, TextInput, UnstyledButton } from "@mantine/core";
import { IconCheck, IconCopy, IconKey, IconPlus, IconRouter } from "@tabler/icons-react";
import { notifications } from "@mantine/notifications";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import type { TFunction } from "i18next";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

import { ApiError } from "../../api/client";
import { intApi } from "../../api/integrations";
import { opsApi } from "../../api/operations";
import { isLocalIp, machinesApi, type AsicAdded, type MachineCode } from "../../api/machines";
import { useAuth } from "../../auth/AuthProvider";
import { errorMessage, isCancelled } from "../../lib/format";
import { useSection } from "../../section";
import "./add-machine.css";

const POLL_MS = 5_000;
type Os = "linux" | "windows";

/** «إضافة جهاز»: on the graphics-card side a code and one command for the machine's terminal (the
 *  agent finds the cards itself); on the ASIC side a name and a local address (the panel reads the
 *  rest from it). The action password is asked by the app's own prompt; cancelling it says nothing. */
export function AddMachineButton() {
  const { t } = useTranslation();
  const { can } = useAuth();
  const { section } = useSection();
  const [open, setOpen] = useState(false);
  if (!can("admin")) return null;
  return (
    <>
      <Button leftSection={<IconPlus size={16} aria-hidden />} onClick={() => setOpen(true)}>{t("add_machine.button")}</Button>
      {open && (section === "asic" ? <AsicDialog onClose={() => setOpen(false)} /> : <GpuDialog onClose={() => setOpen(false)} />)}
    </>
  );
}

function reason(t: TFunction, err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "bad_ip") return t("add_machine.bad_ip");
    if (err.code === "ip_in_use") return t("add_machine.ip_in_use");
    if (err.code === "device_not_found" || err.code === "not_found") return t("add_machine.not_found");
  }
  return errorMessage(t, err);
}

/** Everything the panel shows about the machines refreshes once one is added or re-coded. */
function useRefreshMachines() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["int"] });
    void qc.invalidateQueries({ queryKey: ["earnings"] });
    void qc.invalidateQueries({ queryKey: ["devices"] });
    void qc.invalidateQueries({ queryKey: ["dashboard"] });
  };
}

// ---- the pieces both dialogs use

type StepState = "done" | "current" | "todo";

/** One numbered step: a round mark (a tick once done), its title, and what it holds. */
function Step({ n, state, title, children }: { n: number; state: StepState; title: ReactNode; children?: ReactNode }) {
  return (
    <li className="am-step" data-state={state} aria-current={state === "current" ? "step" : undefined}>
      <span className="am-step-mark" aria-hidden>{state === "done" ? <IconCheck size={14} stroke={3} /> : n}</span>
      <div className="am-step-body">
        <p className="am-step-title">{title}</p>
        {children}
      </div>
    </li>
  );
}

/** A value to copy whole: monospace, left to right, a copy button that says it worked (or didn't). */
export function CopyBox({ value, label, copyLabel, wrap = true }: { value: string; label: string; copyLabel: string; wrap?: boolean }) {
  const { t } = useTranslation();
  const [state, setState] = useState<"idle" | "ok" | "failed">("idle");
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);
  const copy = async () => {
    window.clearTimeout(timer.current);
    try {
      await navigator.clipboard.writeText(value);
      setState("ok");
      timer.current = window.setTimeout(() => setState("idle"), 2_500);
    } catch {
      setState("failed");
    }
  };
  return (
    <div className="am-copy">
      <div className="am-copy-box" data-wrap={wrap || undefined}>
        <code dir="ltr" aria-label={label} className="am-copy-value">{value}</code>
        <Button size="compact-sm" variant={state === "ok" ? "light" : "default"} color={state === "ok" ? "good" : undefined}
          className="am-copy-button" onClick={() => void copy()}
          leftSection={state === "ok" ? <IconCheck size={14} aria-hidden /> : <IconCopy size={14} aria-hidden />}>
          {state === "ok" ? t("add_machine.copied") : copyLabel}
        </Button>
      </div>
      {state === "ok" && <span className="am-sr" role="status">{t("add_machine.copied")}</span>}
      {state === "failed" && <Text size="xs" c="bad" role="alert">{t("add_machine.copy_failed")}</Text>}
    </div>
  );
}

/** The command for the machine's system, to copy and run in its terminal. */
function CommandBox({ issued }: { issued: MachineCode }) {
  const { t } = useTranslation();
  const [os, setOs] = useState<Os>("linux");
  return (
    <div className="am-command">
      <SegmentedControl size="sm" value={os} onChange={(v) => setOs(v as Os)} aria-label={t("add_machine.os")} className="am-os"
        data={(["linux", "windows"] as const).map((v) => ({ value: v, label: t(`add_machine.os_${v}`) }))} />
      <Text size="sm" c="dimmed">{t(os === "windows" ? "add_machine.run_windows" : "add_machine.run_linux")}</Text>
      <CopyBox value={issued.commands[os]} label={t("add_machine.command")} copyLabel={t("add_machine.copy")} />
    </div>
  );
}

// ---- graphics cards: a code and one command

function GpuDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefreshMachines();
  const [issued, setIssued] = useState<MachineCode | null>(null);
  const [name, setName] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const close = () => { if (issued) refresh(); onClose(); };

  const make = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setProblem(null);
    try {
      setIssued(await machinesApi.newGpu(name.trim() || null));
      refresh();
    } catch (err) {
      if (!isCancelled(err)) setProblem(reason(t, err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal opened onClose={close} closeOnClickOutside={false} closeOnEscape={false} centered size="lg" title={t("add_machine.gpu_title")} classNames={{ content: "am", title: "am-title" }}
      closeButtonProps={{ "aria-label": t("common.close") }}>
      <ol className="am-steps">
        <Step n={1} state={issued ? "done" : "current"} title={t("add_machine.step_code")}>
          {issued ? (
            <Group gap="xs" className="am-code-line">
              <Text size="sm" c="dimmed">{t("add_machine.code")}</Text>
              <Badge variant="light" size="lg" radius="sm" className="am-code" dir="ltr">{issued.code}</Badge>
            </Group>
          ) : (
            <form onSubmit={make} className="am-form">
              {problem && <Alert color="bad" variant="light" role="alert">{problem}</Alert>}
              <TextInput label={t("add_machine.name_optional")} description={t("add_machine.name_gpu_hint")} value={name} maxLength={120}
                data-autofocus onChange={(e) => setName(e.currentTarget.value)} />
              <Group justify="flex-end">
                <Button type="submit" loading={busy} leftSection={<IconKey size={16} aria-hidden />}>{t("add_machine.make_code")}</Button>
              </Group>
            </form>
          )}
        </Step>
        <Step n={2} state={issued ? "current" : "todo"} title={t("add_machine.step_run")}>
          {issued && <CommandBox issued={issued} />}
        </Step>
        <Step n={3} state={issued ? "current" : "todo"} title={t("add_machine.step_wait")}>
          {issued && <Arrival deviceId={issued.device_id} />}
        </Step>
      </ol>
      {issued && <Text size="xs" c="dimmed" className="am-note">{t("add_machine.keeps")}</Text>}
      <Group justify="flex-end" mt="md">
        <Button variant={issued ? "filled" : "default"} onClick={close}>{t(issued ? "add_machine.done" : "common.cancel")}</Button>
      </Group>
    </Modal>
  );
}

/** Waits for the new machine's first reading, then names it and the cards its agent found. */
function Arrival({ deviceId }: { deviceId: number }) {
  const { t } = useTranslation();
  const mon = useQuery({
    queryKey: ["add-machine", "monitoring"], queryFn: intApi.monitoring, refetchInterval: POLL_MS, gcTime: 0,
  });
  const seen = mon.data?.devices.find((d) => d.id === deviceId);
  // "done" only after the first reading that follows the code's use (the server's own rule).
  if (seen?.enrolment !== "done") {
    return (
      <div className="am-status" data-state="waiting" role="status">
        <Loader size={16} type="dots" aria-hidden />
        <Text size="sm">{t("add_machine.waiting")}</Text>
      </div>
    );
  }
  const cards = seen.gpus.map((g) => g.name ?? `GPU ${g.index}`);
  return (
    <div className="am-status" data-state="connected" role="status">
      <IconCheck size={18} aria-hidden className="am-status-icon" />
      <div>
        <Text size="sm" fw={600}>{t("add_machine.connected", { name: seen.name })}</Text>
        {cards.length ? (
          <>
            <Text size="sm" c="dimmed">{t("add_machine.cards_found", { count: cards.length })}</Text>
            <ul className="am-cards">{cards.map((c, i) => <li key={i} dir="ltr">{c}</li>)}</ul>
          </>
        ) : <Text size="sm" c="dimmed">{t("add_machine.no_cards")}</Text>}
      </div>
    </div>
  );
}

/** «رمز جديد» in a graphics machine's window: a new code and command for it (an agent reinstalled,
 *  or a token to replace). The old code stops now; the old agent token once the new code is used. */
export function NewCodeButton({ deviceId, name }: { deviceId: number; name: string }) {
  const { t } = useTranslation();
  const refresh = useRefreshMachines();
  const [issued, setIssued] = useState<MachineCode | null>(null);
  const [busy, setBusy] = useState(false);
  const make = async () => {
    setBusy(true);
    try {
      setIssued(await machinesApi.newCode(deviceId));
      refresh();
    } catch (err) {
      if (!isCancelled(err)) notifications.show({ color: "bad", message: reason(t, err) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <Button size="compact-sm" variant="default" loading={busy} leftSection={<IconKey size={14} aria-hidden />} onClick={() => void make()}>
        {t("add_machine.new_code")}
      </Button>
      {issued && (
        <Modal opened onClose={() => setIssued(null)} closeOnClickOutside={false} closeOnEscape={false} centered size="lg" title={t("add_machine.new_code_title", { name })}
          classNames={{ content: "am", title: "am-title" }} closeButtonProps={{ "aria-label": t("common.close") }}>
          <Alert color="warn" variant="light" className="am-warn">{t("add_machine.new_code_note")}</Alert>
          <ol className="am-steps">
            <Step n={1} state="done" title={t("add_machine.step_code")}>
              <Group gap="xs" className="am-code-line">
                <Text size="sm" c="dimmed">{t("add_machine.code")}</Text>
                <Badge variant="light" size="lg" radius="sm" className="am-code" dir="ltr">{issued.code}</Badge>
              </Group>
            </Step>
            <Step n={2} state="current" title={t("add_machine.step_run")}><CommandBox issued={issued} /></Step>
            <Step n={3} state="todo" title={t("add_machine.step_back")}>
              <Text size="sm" c="dimmed">{t("add_machine.renew_wait")}</Text>
            </Step>
          </ol>
          <Group justify="flex-end" mt="md"><Button onClick={() => setIssued(null)}>{t("add_machine.done")}</Button></Group>
        </Modal>
      )}
    </>
  );
}

// ---- ASIC: a name and a local address

/** What came of an address: read and named, or saved and waiting for the machine to answer. */
function AsicResult({ result, ip }: { result: AsicAdded; ip: string }) {
  const { t } = useTranslation();
  if (!result.reachable) {
    return (
      <Alert color="warn" variant="light" role="status" title={t("add_machine.unreached", { name: result.name, ip })}>
        {t("add_machine.unreached_hint")}
      </Alert>
    );
  }
  return (
    <div className="am-status" data-state="connected" role="status">
      <IconCheck size={18} aria-hidden className="am-status-icon" />
      <div>
        <Text size="sm" fw={600}>{t("add_machine.reached", { name: result.name })}</Text>
        {result.model && <Text size="sm" c="dimmed"><bdi>{t("add_machine.reached_model", { model: result.model })}</bdi></Text>}
        {result.kind && <Text size="xs" c="dimmed">{t(`add_machine.via_${result.kind}`)}</Text>}
      </div>
    </div>
  );
}

/** The address field, checked as it is typed once it has been left (or sent). */
function IpInput({ value, onChange, error, autoFocus }: { value: string; onChange: (v: string) => void; error?: string | null; autoFocus?: boolean }) {
  const { t } = useTranslation();
  return (
    <TextInput label={t("add_machine.ip")} description={t("add_machine.ip_hint")} value={value} dir="ltr" inputMode="decimal"
      placeholder="192.168.1.50" autoComplete="off" maxLength={15} required error={error || undefined} data-autofocus={autoFocus || undefined}
      leftSection={<IconRouter size={16} aria-hidden />} onChange={(e) => onChange(e.currentTarget.value.trim())} />
  );
}

function AsicDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefreshMachines();
  const [name, setName] = useState("");
  const [ip, setIp] = useState("");
  const [tried, setTried] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AsicAdded | null>(null);
  const ipBad = tried && !isLocalIp(ip);
  const close = () => { if (result) refresh(); onClose(); };

  const connect = async (e: FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (!isLocalIp(ip)) return;
    setBusy(true);
    setProblem(null);
    try {
      setResult(await machinesApi.addAsic(name.trim() || null, ip));
      refresh();
    } catch (err) {
      if (!isCancelled(err)) setProblem(reason(t, err));
    } finally {
      setBusy(false);
    }
  };
  const again = () => { setResult(null); setName(""); setIp(""); setTried(false); setProblem(null); };

  return (
    <Modal opened onClose={close} closeOnClickOutside={false} closeOnEscape={false} centered size="md" title={t("add_machine.asic_title")} classNames={{ content: "am", title: "am-title" }}
      closeButtonProps={{ "aria-label": t("common.close") }}>
      {result ? (
        <div className="am-form">
          <AsicResult result={result} ip={ip} />
          <Group justify="flex-end" mt="sm">
            <Button variant="default" onClick={again}>{t("add_machine.add_another")}</Button>
            <Button onClick={close}>{t("add_machine.done")}</Button>
          </Group>
        </div>
      ) : (
        <form onSubmit={connect} className="am-form" noValidate>
          <Text size="sm" c="dimmed">{t("add_machine.asic_intro")}</Text>
          {problem && <Alert color="bad" variant="light" role="alert">{problem}</Alert>}
          <IpInput value={ip} onChange={setIp} error={ipBad ? t("add_machine.bad_ip") : null} autoFocus />
          <TextInput label={t("add_machine.name_optional")} description={t("add_machine.name_asic_hint")} value={name} maxLength={120}
            onChange={(e) => setName(e.currentTarget.value)} />
          <Group justify="flex-end" mt="xs">
            <Button variant="default" onClick={close}>{t("common.cancel")}</Button>
            <Button type="submit" loading={busy}>{t("add_machine.connect")}</Button>
          </Group>
        </form>
      )}
    </Modal>
  );
}

/** «تعديل عنوان IP» in an ASIC's window: the same check as adding it, then what answered there. */
export function EditIpButton({ deviceId, name, current }: { deviceId: number; name: string; current: string | null }) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  return (
    <>
      <UnstyledButton className="am-link" onClick={() => setOpen(true)}>{t("add_machine.edit_ip")}</UnstyledButton>
      {open && <EditIpDialog deviceId={deviceId} name={name} current={current} onClose={() => setOpen(false)} />}
    </>
  );
}

function EditIpDialog({ deviceId, name, current, onClose }: { deviceId: number; name: string; current: string | null; onClose: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefreshMachines();
  const [ip, setIp] = useState(current ?? "");
  const [tried, setTried] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<AsicAdded | null>(null);
  const ipBad = tried && !isLocalIp(ip);
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (!isLocalIp(ip)) return;
    setBusy(true);
    setProblem(null);
    try {
      setResult(await machinesApi.setIp(deviceId, ip));
      refresh();
    } catch (err) {
      if (!isCancelled(err)) setProblem(reason(t, err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal opened onClose={onClose} centered size="md" title={t("add_machine.edit_ip_title", { name })} classNames={{ content: "am", title: "am-title" }}
      closeButtonProps={{ "aria-label": t("common.close") }}>
      {result ? (
        <div className="am-form">
          <AsicResult result={result} ip={ip} />
          <Group justify="flex-end" mt="sm"><Button onClick={onClose}>{t("add_machine.done")}</Button></Group>
        </div>
      ) : (
        <form onSubmit={save} className="am-form" noValidate>
          {problem && <Alert color="bad" variant="light" role="alert">{problem}</Alert>}
          <IpInput value={ip} onChange={setIp} error={ipBad ? t("add_machine.bad_ip") : null} autoFocus />
          <Group justify="flex-end" mt="xs">
            <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
            <Button type="submit" loading={busy} disabled={ip === (current ?? "")}>{t("add_machine.save_ip")}</Button>
          </Group>
        </form>
      )}
    </Modal>
  );
}

/** «أرشفة»: the machine leaves every page, list and chart (its past stays in the totals);
 *  Records and tools → archived machines brings it back. Asks once before it acts. */
export function ArchiveButton({ deviceId, name, onDone }: { deviceId: number; name: string; onDone?: () => void }) {
  const { t } = useTranslation();
  const refresh = useRefreshMachines();
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    try {
      await opsApi.archiveDevice(deviceId);
      refresh();
      await qc.invalidateQueries();
      notifications.show({ message: t("machinesUi.archived_done", { name }) });
      setAsking(false);
      onDone?.();
    } catch (err) {
      if (!isCancelled(err)) notifications.show({ color: "bad", message: reason(t, err) });
    } finally {
      setBusy(false);
    }
  };
  return asking ? (
    <Group gap="xs">
      <Text size="sm">{t("machinesUi.archive_ask", { name })}</Text>
      <Button size="compact-sm" color="bad" loading={busy} onClick={() => void go()}>{t("machinesUi.archive_yes")}</Button>
      <Button size="compact-sm" variant="default" onClick={() => setAsking(false)}>{t("common.cancel")}</Button>
    </Group>
  ) : (
    <Button size="compact-sm" variant="default" onClick={() => setAsking(true)}>{t("machinesUi.archive")}</Button>
  );
}
