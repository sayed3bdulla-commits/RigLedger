import { Alert, Group, SegmentedControl, SimpleGrid, Stack, Text } from "@mantine/core";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Area, AreaChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { GpuNow } from "../../api/integrations";
import { projectApi } from "../../api/project";
import type { Language } from "../../i18n";
import { errorMessage, formatHashrate, locale, trimDecimal } from "../../lib/format";
import { panelZone } from "../../lib/panel";

/** The axis time of a reading: the panel's locale and time zone, like every other time it shows. */
export function historyTime(lang: Language, week: boolean): Intl.DateTimeFormat {
  return new Intl.DateTimeFormat(locale(lang), { hour: "2-digit", minute: "2-digit", timeZone: panelZone(), ...(week ? { weekday: "short" } : {}) });
}

const TEMP_MIN = 30;
const TEMP_MAX = 100;

function heat(temp: number, limit: number): "cool" | "warm" | "hot" {
  if (temp >= limit) return "hot";
  return temp >= limit - 10 ? "warm" : "cool";
}

function Meter({ label, value, percent }: { label: string; value: string; percent: number | null }) {
  return (
    <Stack gap={4}>
      <Group justify="space-between" wrap="nowrap" gap="xs">
        <Text size="xs" c="dimmed">{label}</Text>
        <Text size="sm" fw={600} className="figure" dir="ltr">{value}</Text>
      </Group>
      <div className="thin-meter" aria-hidden><span style={{ inlineSize: `${Math.min(100, Math.max(0, percent ?? 0))}%` }} /></div>
    </Stack>
  );
}

/** One card, read at a glance: temperature large and placed on its scale, the rest beneath. */
export function GpuGauge({ gpu, limit, rated }: { gpu: GpuNow; limit: number; rated?: number | null }) {
  const { t } = useTranslation();
  const temp = gpu.temp_c === null ? null : Number(gpu.temp_c);
  const tone = temp === null ? "cool" : heat(temp, limit);
  const position = temp === null ? 0 : ((temp - TEMP_MIN) / (TEMP_MAX - TEMP_MIN)) * 100;
  const vram = gpu.memory_used_mb !== null && gpu.memory_total_mb ? (gpu.memory_used_mb / gpu.memory_total_mb) * 100 : null;
  const power = gpu.power_w === null ? null : Number(gpu.power_w);
  return (
    <Stack gap="md" className="gpu-gauge">
      <Text size="sm" fw={600} dir="ltr" ta="start">{gpu.name ?? `GPU ${gpu.index}`}</Text>
      <Stack gap={6}>
        <Text className={`gauge-temp figure heat-${tone}`} dir="ltr" ta="start">{temp === null ? "—" : `${Math.round(temp)}°C`}</Text>
        <div className="temp-scale" dir="ltr" role="img" aria-label={`${t("monitoring.temp")} ${temp ?? "—"}`}>
          <span className="temp-limit" style={{ left: `${((limit - TEMP_MIN) / (TEMP_MAX - TEMP_MIN)) * 100}%` }} />
          {temp !== null && <span className={`temp-mark heat-bg-${tone}`} style={{ left: `${Math.min(100, Math.max(0, position))}%` }} />}
        </div>
      </Stack>
      {gpu.hashrate_hs !== undefined && gpu.hashrate_hs !== null ? (
        <SimpleGrid cols={2} spacing="md" verticalSpacing="sm">
          <Meter label={t("mining.hashrate_short")} value={formatHashrate(gpu.hashrate_hs)} percent={100} />
          <Meter label={t("monitoring.fan")} value={gpu.fan_rpm ? `${gpu.fan_rpm} RPM` : "—"} percent={gpu.fan_rpm ? (gpu.fan_rpm / 7000) * 100 : null} />
          <Meter label={t("monitoring.power")} value={power !== null ? `${Math.round(power)} W` : rated ? `${rated} W` : "—"} percent={power !== null ? (power / 1000) * 100 : rated ? (rated / 1000) * 100 : null} />
        </SimpleGrid>
      ) : <SimpleGrid cols={2} spacing="md" verticalSpacing="sm">
        <Meter label={t("monitoring.util")} value={gpu.utilization_percent === null ? "—" : `${Math.round(Number(gpu.utilization_percent))}%`} percent={gpu.utilization_percent === null ? null : Number(gpu.utilization_percent)} />
        <Meter label={t("monitoring.fan")} value={gpu.fan_percent === null ? "—" : `${Math.round(Number(gpu.fan_percent))}%`} percent={gpu.fan_percent === null ? null : Number(gpu.fan_percent)} />
        <Meter label={t("monitoring.power")} value={power === null ? "—" : `${Math.round(power)} W`} percent={power === null ? null : (power / 450) * 100} />
        <Meter label={t("monitoring.vram")} value={gpu.memory_used_mb === null ? "—" : `${(gpu.memory_used_mb / 1024).toFixed(1)} / ${((gpu.memory_total_mb ?? 0) / 1024).toFixed(0)} GB`} percent={vram} />
      </SimpleGrid>}
      {gpu.memory_temp_c !== null && <Text size="xs" c="dimmed">{t("monitoring.memory_temp")}: <span dir="ltr">{trimDecimal(gpu.memory_temp_c)}°C</span></Text>}
    </Stack>
  );
}

/** Temperature and power over time, as two small charts rather than one with two scales. */
export function RigHistory({ deviceId }: { deviceId: number }) {
  const { t, i18n } = useTranslation();
  const [hours, setHours] = useState("24");
  const q = useQuery({
    queryKey: ["int", "history", deviceId, hours],
    queryFn: () => projectApi.history(deviceId, Number(hours)),
    refetchInterval: 120_000,
  });
  const points = q.data?.points ?? [];
  if (q.error) return <Alert color="bad" variant="light" role="alert">{t("machinesUi.history_failed", { reason: errorMessage(t, q.error) })}</Alert>;
  if (points.length < 2) return null;
  const time = historyTime(i18n.language as Language, hours === "168");
  const slots = new Map<string, { label: string; temp: number; power: number }>();
  for (const p of points) {
    const s = slots.get(p.at) ?? { label: time.format(new Date(p.at)), temp: 0, power: 0 };
    s.temp = Math.max(s.temp, p.temp_c ?? 0);
    s.power += p.power_w ?? 0;
    slots.set(p.at, s);
  }
  const data = [...slots.values()];
  // The UI kit's tooltip look (.gp-tip), on recharts' own box.
  const tip = { contentStyle: { background: "var(--gp-surface)", border: "1px solid var(--gp-line)", borderRadius: 10, fontSize: 12, color: "var(--gp-ink)" } };
  const chart = (key: "temp" | "power", color: string, unit: string, label: string) => (
    <Stack gap={4}>
      <Text size="xs" c="dimmed">{label}</Text>
      <div dir="ltr" style={{ blockSize: 96, inlineSize: "100%" }}>
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: 0 }}>
            <XAxis dataKey="label" hide />
            <YAxis hide domain={["auto", "auto"]} />
            <Tooltip {...tip} formatter={(v: unknown) => [`${Math.round(Number(v))} ${unit}`, label]} />
            <Area type="monotone" dataKey={key} stroke={color} strokeWidth={2} fill={color} fillOpacity={0.14} dot={false} isAnimationActive={false} />
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </Stack>
  );
  return (
    <Stack gap="xs">
      <Group justify="space-between">
        <Text size="sm" fw={600}>{t("monitoring.history")}</Text>
        <SegmentedControl size="sm" value={hours} onChange={setHours} data={[
          { value: "6", label: t("monitoring.h6") }, { value: "24", label: t("monitoring.h24") }, { value: "168", label: t("monitoring.d7") }]} />
      </Group>
      <SimpleGrid cols={{ base: 1, sm: 2 }} spacing="lg">
        {chart("temp", "var(--series-2)", "°C", t("monitoring.temp"))}
        {chart("power", "var(--series-1)", "W", t("monitoring.power"))}
      </SimpleGrid>
    </Stack>
  );
}
