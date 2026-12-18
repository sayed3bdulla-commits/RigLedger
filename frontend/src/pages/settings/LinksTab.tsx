import { Alert, Badge, Button, Checkbox, Code, Group, List, Loader, Modal, Select, Stack, Switch, Table, Text, TextInput } from "@mantine/core";
import { notifications } from "@mantine/notifications";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { intApi, type Account, type External } from "../../api/integrations";
import { opsApi } from "../../api/operations";
import { useAuth } from "../../auth/AuthProvider";
import { FormModal, today, useSave } from "../../components/FormModal";
import { Panel } from "../../components/ui/Panel";
import type { Language } from "../../i18n";
import { errorMessage, formatDateTime, isCancelled } from "../../lib/format";
import { useSection } from "../../section";
import { SaladSlot } from "./SaladSlot";
import { ErrorAlert } from "../../components/ui/ErrorAlert";

const statusColor = (s: string) => (s === "ok" ? "good" : s === "error" ? "bad" : "gray");

/** «ربط المنصات» (what the integrations page held): the platform accounts of this side, which of them
 *  are used, a sync pass now (as the header's «تحديث البيانات»), and the servers and workers to link
 *  to machines. The Salad card sits on top (SaladSlot). */
export function LinksTab() {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const admin = can("admin");
  const edit = can("edit_operations");
  const qc = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [linking, setLinking] = useState<External | null>(null);
  const [fixing, setFixing] = useState<{ id: number; label: string; coin: string } | null>(null);
  // Each side its own platform links (the owner, 2026-12-13): the cards' and the ASIC's apart.
  const { section } = useSection();
  const [picked, setPicked] = useState<number[]>([]);
  const [removing, setRemoving] = useState(false);
  const status = useQuery({ queryKey: ["int", "status"], queryFn: intApi.status });
  const accounts = useQuery({ queryKey: ["int", "accounts"], queryFn: intApi.accounts });
  const externals = useQuery({ queryKey: ["int", "externals"], queryFn: intApi.externals });
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false) });
  const run = useMutation({
    mutationFn: intApi.runSync,
    onSuccess: () => { void qc.invalidateQueries(); notifications.show({ message: t("integrations.sync_done") }); },
    onError: (e) => { if (!isCancelled(e)) notifications.show({ color: "bad", message: errorMessage(t, e) }); },
  });
  const enable = useMutation({
    mutationFn: ({ id, on }: { id: number; on: boolean }) => intApi.setEnabled(id, on),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["int"] }),
  });
  const accountLabel = (id: number) => accounts.data?.find((a) => a.id === id)?.label ?? String(id);
  const deviceName = (id: number | null) => devices.data?.find((d) => d.id === id)?.name;
  // An account linked to nothing yet has no side: it shows on both until it is linked.
  const onSide = (a: Account) => !a.sides?.length || a.sides.includes(section);
  const shown = accounts.data?.filter(onSide) ?? [];
  const sideOfDevice = (id: number | null) => {
    const d = devices.data?.find((x) => x.id === id);
    return d ? (d.device_type === "asic" ? "asic" : "gpu") : null;
  };
  const shownExternals = externals.data?.filter((x) => {
    const side = sideOfDevice(x.device_id);
    if (side) return side === section;
    const a = accounts.data?.find((y) => y.id === x.integration_account_id);
    return !a || onSide(a);
  }) ?? [];
  const unused = shown.filter((a) => a.used === false);
  const chosen = shown.filter((a) => picked.includes(a.id));
  const toggle = (id: number, on: boolean) => setPicked((list) => (on ? [...list, id] : list.filter((x) => x !== id)));

  return (
    <div className="settings-body">
      {/* WAVE 2: the Salad card (machines and lifetime-earnings entries) mounts here. */}
      <SaladSlot />

      {section === "gpu" && status.data && !status.data.clore_key_set && (
        <Alert color="warn" variant="light" title={t("integrations.clore_title")}>
          <Text size="sm">{t("integrations.clore_steps")}</Text>
          <Code block dir="ltr" mt="xs">sudo nano /etc/gpu-platform/env{"\n"}sudo systemctl restart gpu-platform-api</Code>
        </Alert>
      )}

      <Panel title={t("integrations.accounts_side", { side: t(`section.${section}`) })}
        hint={<>
          {t("integrations.last_success")}: {status.data?.last_success_at ? formatDateTime(status.data.last_success_at, lang) : t("integrations.never")}
          {" · "}{t("settings.links_note")}
          {shown.length > 0 && <> · <span>{t("integrations.use_summary", { used: shown.length - unused.length, unused: unused.length })}</span></>}
        </>}
        actions={admin && <>
          {unused.length > 0 && <Button size="xs" variant="subtle" onClick={() => setPicked(unused.map((a) => a.id))}>{t("integrations.pick_unused", { count: unused.length })}</Button>}
          {picked.length > 0 && <Button size="xs" variant="subtle" color="gray" onClick={() => setPicked([])}>{t("integrations.pick_none")}</Button>}
          {shown.length > 0 && (
            <Button size="xs" color="bad" variant="light" disabled={chosen.length === 0} onClick={() => setRemoving(true)}>
              {t("integrations.remove_picked", { count: chosen.length })}
            </Button>
          )}
          <Button size="xs" variant="default" onClick={() => setAdding(true)}>{t("integrations.add_kryptex")}</Button>
          <Button size="xs" loading={run.isPending} onClick={() => run.mutate()}>{t("integrations.run_now")}</Button>
        </>}>
        {accounts.isPending && <Loader size="sm" />}
        <ErrorAlert error={accounts.error} />
        {accounts.data && shown.length === 0 && <Text size="sm">{t("integrations.no_accounts")}</Text>}
        {shown.length > 0 && (
          <Table.ScrollContainer minWidth={720}>
            <Table verticalSpacing="sm" aria-label={t("integrations.accounts")}>
              <Table.Thead>
                <Table.Tr>
                  {admin && <Table.Th w={36}><Checkbox size="xs" aria-label={t("integrations.pick_all")}
                    checked={chosen.length === shown.length} indeterminate={chosen.length > 0 && chosen.length < shown.length}
                    onChange={(e) => setPicked(e.currentTarget.checked ? shown.map((a) => a.id) : [])} /></Table.Th>}
                  <Table.Th>{t("integrations.account")}</Table.Th>
                  <Table.Th>{t("integrations.use")}</Table.Th>
                  <Table.Th>{t("integrations.status")}</Table.Th>
                  <Table.Th>{t("integrations.last_ok")}</Table.Th>
                  <Table.Th>{t("integrations.last_run")}</Table.Th>
                  {admin && <Table.Th>{t("integrations.enabled")}</Table.Th>}
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shown.map((a) => (
                  <Table.Tr key={a.id} data-unused={a.used === false || undefined}>
                    {admin && <Table.Td><Checkbox size="xs" aria-label={t("integrations.pick", { label: a.label })}
                      checked={picked.includes(a.id)} onChange={(e) => toggle(a.id, e.currentTarget.checked)} /></Table.Td>}
                    <Table.Td dir="ltr">{a.label}</Table.Td>
                    <Table.Td><UseBadge a={a} /></Table.Td>
                    <Table.Td>
                      <Stack gap={4}>
                        <Badge variant="light" color={statusColor(a.status)} w="fit-content">{t(`integrations.status_${a.status}`)}</Badge>
                        {a.last_error && <Text size="xs" c="bad">{a.last_error}</Text>}
                        {admin && a.platform === "kryptex" && a.status === "error" && (
                          <Button size="compact-xs" variant="light" w="fit-content"
                            onClick={() => setFixing({ id: a.id, label: a.label, coin: (a.coin ?? "").split("-")[0] })}>{t("integrations.fix_coin")}</Button>
                        )}
                        {a.backoff_until && <Text size="xs" c="dimmed">{t("integrations.backoff")} {formatDateTime(a.backoff_until, lang)}</Text>}
                      </Stack>
                    </Table.Td>
                    <Table.Td>{a.last_success_at ? formatDateTime(a.last_success_at, lang) : t("integrations.never")}</Table.Td>
                    <Table.Td>
                      {a.last_run ? (
                        <Text size="xs">{t("integrations.run_counts", { fetched: a.last_run.fetched, inserted: a.last_run.inserted, updated: a.last_run.updated })}</Text>
                      ) : t("common.none")}
                    </Table.Td>
                    {admin && (
                      <Table.Td>
                        <Switch checked={a.is_enabled} aria-label={t("integrations.enabled")}
                          onChange={(e) => enable.mutate({ id: a.id, on: e.currentTarget.checked })} />
                      </Table.Td>
                    )}
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Panel>

      <Panel title={t("integrations.links")} hint={t("integrations.links_note")}>
        {externals.data && shownExternals.length === 0 && <Text size="sm">{t("integrations.no_externals")}</Text>}
        {shownExternals.length > 0 && (
          <Table.ScrollContainer minWidth={560}>
            <Table verticalSpacing="sm" aria-label={t("integrations.links")}>
              <Table.Tbody>
                {shownExternals.map((x) => (
                  <Table.Tr key={`${x.integration_account_id}:${x.external_id}`}>
                    <Table.Td dir="ltr">{accountLabel(x.integration_account_id)}</Table.Td>
                    <Table.Td dir="ltr">{x.external_id}</Table.Td>
                    <Table.Td>{formatDateTime(x.last_seen_at, lang)}</Table.Td>
                    <Table.Td>
                      {x.device_id ? <Badge variant="light" color="good">{deviceName(x.device_id)}</Badge> : edit ? (
                        <Button size="xs" variant="default" onClick={() => setLinking(x)}>{t("integrations.link")}</Button>
                      ) : <Badge variant="light" color="gray">{t("integrations.unlinked")}</Badge>}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        )}
      </Panel>

      <KryptexForm opened={adding} onClose={() => setAdding(false)} />
      <LinkForm external={linking} onClose={() => setLinking(null)} platform={accounts.data?.find((a) => a.id === linking?.integration_account_id)?.platform} />
      <FixCoin target={fixing} onClose={() => setFixing(null)} />
      <RemoveAccounts accounts={removing ? chosen : []} onClose={() => setRemoving(false)} onDone={() => { setRemoving(false); setPicked([]); }} />
    </div>
  );
}

/** In use or not, and why: linked to a machine, or something came in during the last two weeks. */
function UseBadge({ a }: { a: Account }) {
  const { t, i18n } = useTranslation();
  if (a.used === undefined) return null;
  if (!a.used) {
    return (
      <Stack gap={2}>
        <Badge variant="outline" color="gray" w="fit-content">{t("integrations.unused")}</Badge>
        <Text size="xs" c="dimmed">{a.last_income_at ? t("integrations.last_income", { when: formatDateTime(a.last_income_at, i18n.language as Language) }) : t("integrations.never_income")}</Text>
      </Stack>
    );
  }
  return (
    <Stack gap={2}>
      <Badge variant="light" color="good" w="fit-content">{t("integrations.used")}</Badge>
      <Text size="xs" c="dimmed" dir="auto">{a.used_why === "linked" && a.machines?.length ? a.machines.join("، ") : t("integrations.used_income")}</Text>
    </Stack>
  );
}

/** Removes the chosen accounts: one that never brought anything is deleted; one with history leaves the
 *  list and is no longer read, its past staying in the books. One still in use is named first. */
function RemoveAccounts({ accounts, onClose, onDone }: { accounts: Account[]; onClose: () => void; onDone: () => void }) {
  const { t } = useTranslation();
  const qc = useQueryClient();
  const remove = useMutation({
    mutationFn: () => intApi.removeAccounts(accounts.map((a) => a.id)),
    onSuccess: (r) => {
      void qc.invalidateQueries({ queryKey: ["int"] });
      notifications.show({ message: t("integrations.removed", { count: r.deleted.length + r.hidden.length }) });
      onDone();
    },
  });
  const inUse = accounts.filter((a) => a.used);
  return (
    <Modal opened={accounts.length > 0} onClose={onClose} centered title={t("integrations.remove_title", { count: accounts.length })}>
      <Stack gap="sm">
        <List size="sm" spacing={2}>{accounts.map((a) => <List.Item key={a.id}><span dir="ltr">{a.label}</span></List.Item>)}</List>
        {inUse.length > 0 && <Alert color="warn" variant="light">{t("integrations.remove_in_use", { names: inUse.map((a) => a.label).join("، ") })}</Alert>}
        <Text size="sm" c="dimmed">{t("integrations.remove_note")}</Text>
        <ErrorAlert error={remove.error} />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>{t("common.cancel")}</Button>
          <Button color="bad" loading={remove.isPending} onClick={() => remove.mutate()}>{t("integrations.remove_confirm")}</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** «تصحيح العملة»: a Kryptex account whose coin was typed wrong ("xmr-mine") fails every read;
 *  its coin is corrected here, keeping its address. Kryptex is asked once whether it has that pool. */
function FixCoin({ target, onClose }: { target: { id: number; label: string; coin: string } | null; onClose: () => void }) {
  const { t } = useTranslation();
  const [coin, setCoin] = useState("");
  useEffect(() => setCoin(target?.coin ?? ""), [target]);
  const s = useSave(() => intApi.setCoin(target!.id, coin.trim().toLowerCase()), "int", onClose);
  return (
    <FormModal title={t("integrations.fix_coin_title", { label: target?.label ?? "" })} opened={target !== null} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (/^[a-z0-9-]{2,24}$/.test(coin.trim().toLowerCase()) ? s.save() : s.setError(t("common.required")))}>
      <Text size="sm">{t("integrations.fix_coin_hint")}</Text>
      <TextInput label={t("integrations.coin")} value={coin} dir="ltr" onChange={(e) => setCoin(e.currentTarget.value)} />
    </FormModal>
  );
}

function KryptexForm({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { t } = useTranslation();
  const [f, setF] = useState({ coin: "", address: "" });
  const s = useSave(() => intApi.addKryptex({ coin: f.coin.trim().toLowerCase(), address: f.address.trim() }), "int", () => { setF({ coin: "", address: "" }); onClose(); });
  return (
    <FormModal title={t("integrations.add_kryptex")} opened={opened} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (f.coin.trim() && f.address.trim() ? s.save() : s.setError(t("common.required")))}>
      <TextInput label={t("integrations.coin")} description={t("integrations.coin_hint")} value={f.coin} dir="ltr" onChange={(e) => setF({ ...f, coin: e.currentTarget.value })} />
      <TextInput label={t("integrations.address")} description={t("integrations.address_hint")} value={f.address} dir="ltr" onChange={(e) => setF({ ...f, address: e.currentTarget.value })} />
    </FormModal>
  );
}

function LinkForm({ external, onClose, platform }: { external: External | null; onClose: () => void; platform?: string }) {
  const { t } = useTranslation();
  const devices = useQuery({ queryKey: ["devices", "list", false], queryFn: () => opsApi.devices(false), enabled: external !== null });
  const [device, setDevice] = useState<string | null>(null);
  const [from, setFrom] = useState(today());
  const s = useSave(() => intApi.addLink({
    device_id: Number(device), integration_account_id: external!.integration_account_id, external_id: external!.external_id,
    role: platform === "clore" ? "rental" : "mining", active_from: from,
  }), "int", () => { setDevice(null); onClose(); });
  return (
    <FormModal title={`${t("integrations.link")}: ${external?.external_id ?? ""}`} opened={external !== null} onClose={onClose} error={s.error} busy={s.busy}
      onSubmit={() => (device ? s.save() : s.setError(t("common.required")))}>
      <Select label={t("rentals.device")} value={device} onChange={setDevice} data={(devices.data ?? []).map((d) => ({ value: String(d.id), label: d.name }))} />
      <TextInput type="date" label={t("integrations.active_from")} description={t("integrations.active_from_hint")} value={from} dir="ltr" onChange={(e) => setFrom(e.currentTarget.value)} />
    </FormModal>
  );
}
