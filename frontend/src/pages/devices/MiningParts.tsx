import { Accordion, ActionIcon, Alert, Badge, Button, Code, Group, Select, SimpleGrid, Stack, Table, Text, TextInput, Title, Tooltip } from "@mantine/core";
import { IconCheck, IconCopy } from "@tabler/icons-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import { intApi, type MiningAccount } from "../../api/integrations";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE } from "../../components/FormModal";
import type { Section } from "../../section";
import { PerDayLine, useEarnings } from "./DailyEarnings";
import type { Language } from "../../i18n";
import { currencyCode } from "../../lib/panel";
import { errorMessage, formatCost, formatDateTime, formatHashrate, formatMoney, localNow, ltr, trimDecimal } from "../../lib/format";

const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
const REFRESH_MS = 60_000;
const coin = (v: string | number | undefined, c: string) => (v === undefined ? "—" : ltr(`${trimDecimal(String(v))} ${c}`));
const shortCoin = (v: string | number | undefined, c: string) => (v === undefined ? "—" : ltr(`${Number(v).toFixed(4)} ${c}`));

/** The pool accounts of this side, with the same query (and poll) the whole page shares. */
export function useMiningAccounts(section: Section) {
  const q = useQuery({ queryKey: ["int", "mining"], queryFn: intApi.mining, refetchInterval: REFRESH_MS });
  return { q, accounts: (q.data?.accounts ?? []).filter((a) => (a.side ?? "gpu") === section) };
}

/** An account cut down to what belongs to one machine: its own workers, or the whole account when
 *  the account is the machine's (an ASIC mining to its own pool wallet). Null when none. */
export function accountFor(a: MiningAccount, deviceId: number): MiningAccount | null {
  if (a.device_ids?.includes(deviceId)) return a;
  const workers = a.workers.filter((w) => w.device_id === deviceId);
  // Rewards are booked per machine; payouts go to the shared wallet, so they stay whole.
  return workers.length ? { ...a, workers, rewards: a.rewards.filter((r) => r.device_id === deviceId) } : null;
}

function uptime(seconds: number | null, t: (k: string, o?: Record<string, unknown>) => string) {
  if (seconds === null) return "—";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  return days ? t("mining.up_days", { days, hours }) : t("mining.up_hours", { hours, minutes: Math.floor((seconds % 3600) / 60) });
}

/** What a machine itself reports, read directly on the local network (its drawer). */
function Machines({ accounts, deviceId }: { accounts: MiningAccount[]; deviceId: number }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const q = useQuery({ queryKey: ["int", "machines"], queryFn: intApi.machines, refetchInterval: REFRESH_MS });
  const earnings = useEarnings();
  const list = (q.data?.machines ?? []).filter((m) => m.device_id === deviceId);
  if (!list.length) return null;
  return (
    <Stack gap="xs">
      <Table.ScrollContainer minWidth={900}>
        <Table verticalSpacing="md" aria-label={t("mining.machines")}>
          <Table.Thead><Table.Tr>
            <Table.Th>{t("mining.machine")}</Table.Th><Table.Th>{t("mining.state")}</Table.Th><Table.Th>{t("mining.hashrate_short")}</Table.Th>
            <Table.Th>{t("mining.temp")}</Table.Th><Table.Th>{t("mining.power")}</Table.Th><Table.Th>{t("mining.fans")}</Table.Th>
            <Table.Th>{t("mining.shares")}</Table.Th><Table.Th>{t("mining.month_income")}</Table.Th><Table.Th>{t("mining.wallet")}</Table.Th>
          </Table.Tr></Table.Thead>
          <Table.Tbody>
            {list.map((m) => (
              <Table.Tr key={m.id}>
                <Table.Td>
                  <Text fw={700} size="sm">{m.name}</Text>
                  <Text size="xs" c="dimmed" dir="ltr" ta="start">{m.ip}</Text>
                  <Text size="xs" c="dimmed">{uptime(m.uptime_seconds, t)}</Text>
                </Table.Td>
                <Table.Td style={num}><Badge variant="light" styles={{ label: { overflow: "visible" } }} style={{ overflow: "visible" }} color={m.ok && Number(m.hashrate) > 0 ? "good" : "bad"}>{m.ok ? (Number(m.hashrate) > 0 ? t("mining.state_running") : t("mining.state_stopped")) : t("mining.unreachable")}</Badge></Table.Td>
                <Table.Td style={num}><Text span fw={700}>{formatHashrate(m.hashrate)}</Text></Table.Td>
                <Table.Td style={num}>{m.temp_c ? ltr(`${Math.round(Number(m.temp_c))}°C`) : "—"}</Table.Td>
                <Table.Td style={num}>{m.power_w ? ltr(`${Math.round(Number(m.power_w))} W`) : m.rated_power_w ? <span title={t("mining.rated_power")}>{ltr(`${m.rated_power_w} W`)}</span> : "—"}</Table.Td>
                <Table.Td style={num}>{m.fans_rpm.length ? ltr(`${Math.max(...m.fans_rpm)} RPM`) : "—"}</Table.Td>
                <Table.Td style={num}>{m.accepted === null ? "—" : t("mining.shares_value", { valid: m.accepted, bad: (m.rejected ?? 0) + (m.stale ?? 0) })}</Table.Td>
                <Table.Td style={num}>
                  <Text fw={700} span>{formatMoney(m.month_usd ?? "0", lang)}</Text>
                  {(() => {
                    const e = earnings.data?.devices.find((d) => d.device_id === m.device_id);
                    return e ? <PerDayLine usd={e.per_day} basis={e.basis} days={e.measured?.days} /> : null;
                  })()}
                </Table.Td>
                <Table.Td style={num}>
                  {(() => {
                    // Mining to its own wallet on the pool: the pool holds it until the payout line.
                    const pool = accounts.find((a) => a.device_ids?.includes(m.device_id));
                    if (!pool) return null;
                    return (
                      <>
                        <Text span size="sm" fw={600}>{ltr(`${trimDecimal(String(pool.balance?.total ?? 0))} ${pool.coin}`)}</Text>
                        {pool.balance_usd && <Text size="xs" c="dimmed">{formatMoney(pool.balance_usd, lang)}</Text>}
                        <Text size="xs" c="dimmed">{pool.balance?.threshold ? t("mining.at_pool", { threshold: ltr(`${trimDecimal(String(pool.balance.threshold))} ${pool.coin}`) }) : t("mining.at_pool_plain")}</Text>
                      </>
                    );
                  })()}
                  {accounts.some((a) => a.device_ids?.includes(m.device_id)) ? null : m.balance === null ? <Text size="xs" c="dimmed">{t("mining.no_wallet")}</Text> : <>
                    <Text span size="sm" fw={600}>{ltr(`${trimDecimal(m.balance)} ${m.coin}`)}</Text>
                    {m.balance_usd && <Text size="xs" c="dimmed">{formatMoney(m.balance_usd, lang)}</Text>}
                    <Text size="xs" c="dimmed">{t("mining.on_chain")}</Text>
                  </>}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      {list.filter((m) => m.error).map((m) => <Alert key={m.id} color="bad" variant="light">{m.name}: {m.error}</Alert>)}
      <Text size="xs" c="dimmed">{t("mining.machines_note")}</Text>
    </Stack>
  );
}

/** Income read from the pool's own dashboard, for a machine whose pool can't be read automatically. */
export function ManualIncomeBlock({ pooled }: { pooled: Array<number | null> }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const qc = useQueryClient();
  const machines = useQuery({ queryKey: ["int", "machines"], queryFn: intApi.machines, refetchInterval: REFRESH_MS });
  const rows = useQuery({ queryKey: ["int", "manual-income"], queryFn: intApi.manualIncome });
  const eligible = (machines.data?.machines ?? []).filter((m) => !m.address && !pooled.includes(m.device_id));
  const today = localNow().slice(0, 10);
  const [device, setDevice] = useState<string | null>(null);
  const [day, setDay] = useState(today);
  const [amount, setAmount] = useState("");
  const [currency, setCurrency] = useState("USD");
  const [note, setNote] = useState("");
  const [bad, setBad] = useState(false);
  const chosen = device ?? (eligible[0] ? String(eligible[0].device_id) : null);
  const done = () => { void qc.invalidateQueries(); };
  const add = useMutation({
    mutationFn: () => intApi.addManualIncome({ device_id: Number(chosen), day, amount, currency, ...(note.trim() ? { note: note.trim() } : {}) }),
    onSuccess: () => { setAmount(""); setNote(""); done(); },
  });
  const remove = useMutation({ mutationFn: intApi.deleteManualIncome, onSuccess: done });
  if (!eligible.length && !rows.data?.rows.length) return null;
  const submit = () => {
    const ok = DECIMAL_RE.test(amount) && Number(amount) > 0;
    setBad(!ok);
    if (ok && chosen) add.mutate();
  };
  return (
    <Stack gap="xs">
      <Title order={2}>{t("mining.manual_title")}</Title>
      <Text size="sm" c="dimmed">{t("mining.manual_intro")}</Text>
      {can("edit_operations") && eligible.length > 0 && (
        <form onSubmit={(e) => { e.preventDefault(); submit(); }} noValidate>
          <Group align="flex-start" gap="sm" wrap="wrap">
            {eligible.length > 1 && <Select label={t("mining.machine")} w={170} allowDeselect={false} value={chosen} onChange={setDevice} data={eligible.map((m) => ({ value: String(m.device_id), label: m.name }))} />}
            <TextInput type="date" label={t("common.date")} value={day} max={today} dir="ltr" onChange={(e) => setDay(e.currentTarget.value)} />
            <TextInput label={t("mining.manual_amount")} w={150} dir="ltr" inputMode="decimal" value={amount} error={bad ? t("common.invalid_amount") : undefined} onChange={(e) => setAmount(e.currentTarget.value.trim())} />
            <Select label={t("mining.manual_currency")} w={110} allowDeselect={false} value={currency} onChange={(v) => setCurrency(v ?? "USD")} data={["USD", "BHD", "BCH", "BSV"].map((c) => ({ value: c, label: currencyCode(c) }))} />
            <TextInput label={t("common.notes")} w={220} value={note} maxLength={500} onChange={(e) => setNote(e.currentTarget.value)} />
            <Button type="submit" mt={25} loading={add.isPending} disabled={!amount}>{t("mining.manual_add")}</Button>
          </Group>
        </form>
      )}
      {add.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, add.error)}</Alert>}
      {!!rows.data?.rows.length && (
        <Table.ScrollContainer minWidth={520}>
          <Table verticalSpacing="xs" aria-label={t("mining.manual_title")}>
            <Table.Tbody>
              {rows.data.rows.map((r) => (
                <Table.Tr key={r.id}>
                  <Table.Td style={num}>{ltr(r.day)}</Table.Td>
                  <Table.Td>{r.device_name}</Table.Td>
                  <Table.Td style={num}>{ltr(`${trimDecimal(r.amount)} ${r.currency}`)}</Table.Td>
                  <Table.Td style={num} fw={700}>{r.usd ? formatMoney(r.usd, lang) : "—"}</Table.Td>
                  <Table.Td><Text size="sm" c="dimmed">{r.note}</Text></Table.Td>
                  {can("edit_operations") && <Table.Td ta="end"><Button size="compact-xs" variant="subtle" color="bad" loading={remove.isPending} onClick={() => remove.mutate(r.id)}>{t("common.delete")}</Button></Table.Td>}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
    </Stack>
  );
}

/** What the pool still needs before it pays this address; null when it isn't under the line. */
function toPayout(a: MiningAccount): number | null {
  const total = a.balance?.total, line = a.balance?.threshold;
  return total !== undefined && line && total < line ? line - total : null;
}

/** The wallet address, short to read and whole to copy (a miner needs every character). */
function AddressLine({ address }: { address: string }) {
  const { t } = useTranslation();
  const [copied, setCopied] = useState<"ok" | "failed" | null>(null);
  const short = address.length > 22 ? `${address.slice(0, 12)}…${address.slice(-6)}` : address;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(address);
      setCopied("ok");
    } catch {
      setCopied("failed");
    }
  };
  return (
    <>
      <Group gap={2} wrap="nowrap" mt={2}>
        <Text size="xs" c="dimmed" ff="monospace" dir="ltr" title={address} aria-label={`${t("mining.address")}: ${address}`}>{short}</Text>
        <Tooltip label={copied === "ok" ? t("mining.address_copied") : t("mining.copy_address")} withArrow>
          <ActionIcon size="sm" variant="subtle" color={copied === "ok" ? "good" : "gray"} aria-label={t("mining.copy_address")} onClick={() => void copy()}>
            {copied === "ok" ? <IconCheck size={14} /> : <IconCopy size={14} />}
          </ActionIcon>
        </Tooltip>
      </Group>
      {copied === "ok" && <Text size="xs" c="good" role="status">{t("mining.address_copied")}</Text>}
      {copied === "failed" && (
        <>
          <Text size="xs" c="bad" role="alert">{t("mining.copy_address_failed")}</Text>
          <Code block dir="ltr" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", userSelect: "all" }}>{address}</Code>
        </>
      )}
    </>
  );
}

/** One pool account's workers, for a machine's drawer (the address change is among its actions). */
function AccountRows({ a }: { a: MiningAccount }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const today = (
    <Table.Td style={num}>
      <Text span fw={700} size="sm">{formatCost(a.earned_today_usd ?? "0", lang)}</Text>
      <Text size="xs" c="dimmed">{shortCoin(a.earned_today ?? "0", a.coin)}</Text>
    </Table.Td>
  );
  const share = a.balance?.total !== undefined && a.balance?.threshold ? Math.min(100, (a.balance.total / a.balance.threshold) * 100) : null;
  const left = toPayout(a);
  const balance = (
    <Table.Td style={num}>
      <Text span size="sm" fw={600}>{shortCoin(a.balance?.total, a.coin)}</Text>
      {a.balance_usd && <Text span size="xs" c="dimmed"> {formatCost(a.balance_usd, lang)}</Text>}
      {share !== null && (
        <div className="thin-meter" role="progressbar" aria-valuenow={share} aria-valuemin={0} aria-valuemax={100} aria-label={t("mining.balance")} style={{ marginBlockStart: 6 }}>
          <span style={{ inlineSize: `${share}%` }} />
        </div>
      )}
      {a.balance?.threshold !== undefined && (
        <Text size="xs" c="dimmed">
          {t("mining.threshold")} {coin(a.balance.threshold, a.coin)}
          {left !== null && <>، {t("mining.left_to_pay", { amount: shortCoin(left, a.coin) })}</>}
        </Text>
      )}
    </Table.Td>
  );
  // Where the coins wait: the pool keeps each address apart, so finishing one means mining to it.
  const wallet = a.address ? <AddressLine address={a.address} /> : null;
  if (a.workers.length === 0) {
    return (
      <Table.Tr>
        <Table.Td><Text fw={600} size="sm">{a.label}</Text>{wallet}</Table.Td>
        <Table.Td><Badge variant="light" color="gray" styles={{ label: { overflow: "visible" } }} style={{ overflow: "visible" }}>{t("mining.not_connected")}</Badge></Table.Td>
        <Table.Td>—</Table.Td><Table.Td>—</Table.Td>{today}{balance}<Table.Td>—</Table.Td>
      </Table.Tr>
    );
  }
  return (
    <>
      {a.workers.map((w, i) => {
        const waiting = w.state !== "running" && w.connected === true;
        const silent = waiting && !!w.last_share; // it has mined before, so this isn't a first share
        return (
          <Table.Tr key={w.name}>
            <Table.Td>
              <Text fw={700} size="sm" dir="ltr" ta="start">{w.name}</Text>
              {w.device_name && <Text size="xs" c="dimmed">{w.device_name}</Text>}
              <Text size="xs" c="dimmed">{a.coin}{w.software ? `، ${w.software}` : ""}</Text>
              {i === 0 && wallet}
              {w.running_seconds != null && <Text size="xs" c="dimmed" title={t("mining.running_hint")}>{uptime(w.running_seconds, t)}</Text>}
            </Table.Td>
            <Table.Td style={num}><Badge variant="light" styles={{ label: { overflow: "visible" } }} style={{ overflow: "visible" }} color={w.state === "running" ? "good" : waiting && !silent ? "warn" : "bad"}>{silent ? t("mining.state_no_shares") : waiting ? t("mining.state_waiting") : t(`mining.state_${w.state}`)}</Badge></Table.Td>
            <Table.Td style={num}><Text span fw={700}>{formatHashrate(w.hashrate)}</Text></Table.Td>
            <Table.Td style={num}>{formatHashrate(w.hashrate_24h)}</Table.Td>
            {today}{balance}
            <Table.Td style={num}>
              {w.last_share ? formatDateTime(w.last_share, lang) : "—"}
              {w.valid != null && <Text size="xs" c="dimmed">{t("mining.shares_value", { valid: w.valid, bad: (w.stale ?? 0) + (w.invalid ?? 0) })}</Text>}
            </Table.Td>
          </Table.Tr>
        );
      })}
    </>
  );
}

function History({ a }: { a: MiningAccount }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const name = a.workers.map((w) => w.name).join("، ") || a.label;
  return (
    <Accordion.Item value={String(a.id)}>
      <Accordion.Control>{t("mining.history")}: {name}</Accordion.Control>
      <Accordion.Panel>
        <SimpleGrid cols={{ base: 1, md: 2 }} spacing="xl">
          <Stack gap="xs">
            <Title order={3}>{t("mining.rewards")}</Title>
            <Text size="xs" c="dimmed">{t("mining.rewards_note")}</Text>
            {a.rewards.length === 0 ? <Text size="sm">{t("mining.no_rewards")}</Text> : (
              <Table aria-label={t("mining.rewards")}>
                <Table.Tbody>
                  {a.rewards.map((r) => (
                    <Table.Tr key={r.day}>
                      <Table.Td style={num}>{ltr(r.day)}</Table.Td>
                      <Table.Td style={num}>{coin(r.amount, a.coin)}</Table.Td>
                      <Table.Td style={num}>{r.usd ? formatMoney(r.usd, lang) : t("mining.no_price")}</Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            )}
          </Stack>
          <Stack gap="xs">
            <Title order={3}>{t("mining.payouts")}</Title>
            <Text size="xs" c="dimmed">{t("mining.payouts_note")}</Text>
            {a.payouts.length === 0 ? <Text size="sm">{t("mining.no_payouts")}</Text> : (
              <Table.ScrollContainer minWidth={420}>
                <Table aria-label={t("mining.payouts")}>
                  <Table.Tbody>
                    {a.payouts.map((p) => (
                      <Table.Tr key={p.id}>
                        <Table.Td style={num}>{formatDateTime(p.paid_at, lang)}</Table.Td>
                        <Table.Td style={num}>{coin(p.amount, p.coin)}</Table.Td>
                        <Table.Td dir="ltr"><Text size="xs" c="dimmed" truncate maw={160}>{p.txid}</Text></Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )}
          </Stack>
        </SimpleGrid>
      </Accordion.Panel>
    </Accordion.Item>
  );
}

/** One machine's mining, for its drawer: what the machine reports on the network (ASIC), its pool
 *  workers, today, the balance, and its rewards and payouts. Null when it mines nowhere we read. */
export function MachineMining({ deviceId, section }: { deviceId: number; section: Section }) {
  const { t } = useTranslation();
  const { accounts } = useMiningAccounts(section);
  const mine = accounts.map((a) => accountFor(a, deviceId)).filter((a): a is MiningAccount => a !== null);
  return (
    <Stack gap="md">
      {section === "asic" && <Machines accounts={accounts} deviceId={deviceId} />}
      {mine.filter((a) => a.last_error).map((a) => <Alert key={a.id} color="bad" variant="light">{a.label}: {a.last_error}</Alert>)}
      {mine.length > 0 && (
        <Table.ScrollContainer minWidth={820}>
          <Table verticalSpacing="md" aria-label={t("mining.workers")}>
            <Table.Thead><Table.Tr>
              <Table.Th>{t(section === "asic" ? "mining.machine" : "mining.card")}</Table.Th>
              <Table.Th>{t("mining.state")}</Table.Th>
              <Table.Th>{t("mining.hashrate")}</Table.Th>
              <Table.Th>{t("mining.hashrate_24h")}</Table.Th>
              <Table.Th>{t("mining.today")}</Table.Th>
              <Table.Th>{t("mining.balance")}</Table.Th>
              <Table.Th>{t("mining.last_share")}</Table.Th>
            </Table.Tr></Table.Thead>
            <Table.Tbody>{mine.map((a) => <AccountRows key={a.id} a={a} />)}</Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {mine.length > 0 && (
        <Accordion variant="default" chevronPosition="left">
          {mine.map((a) => <History key={a.id} a={a} />)}
        </Accordion>
      )}
    </Stack>
  );
}

/** Whether a machine has anything for the drawer's mining section. */
export function useMinesSomewhere(deviceId: number | null, section: Section): boolean {
  const { accounts } = useMiningAccounts(section);
  const machines = useQuery({ queryKey: ["int", "machines"], queryFn: intApi.machines, refetchInterval: REFRESH_MS, enabled: section === "asic" });
  if (deviceId === null) return false;
  return accounts.some((a) => accountFor(a, deviceId) !== null)
    || (section === "asic" && !!machines.data?.machines.some((m) => m.device_id === deviceId));
}
