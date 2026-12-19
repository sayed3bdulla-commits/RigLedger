import { Accordion, Alert, Anchor, Badge, Button, Group, Loader, NumberInput, Slider, Stack, Table, Text, TextInput, Title } from "@mantine/core";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { economics, marketApi, PLATFORMS, type CardDetail, type PlatformKey, type PlatformStats } from "../../api/market";
import { useAuth } from "../../auth/AuthProvider";
import { DECIMAL_RE } from "../../components/FormModal";
import type { Language } from "../../i18n";
import { errorMessage, formatDateTime, formatMoney, kwhUnit, ltr, normalizeAmount } from "../../lib/format";
import { NAMES } from "./RentalPrices";
import { RentalSummary } from "./RentalSummary";
import { hourPrice, smallSample } from "./shared";

const COLORS: Record<PlatformKey, string> = {
  clore: "var(--series-1)", vast: "var(--series-2)", akash: "var(--series-3)", simplepod: "var(--series-4)", nosana: "var(--series-5)",
};
const num = { fontVariantNumeric: "tabular-nums", whiteSpace: "nowrap" } as const;
const axis = { fontSize: 11, fill: "var(--muted)" };

export function MarketCardPage() {
  const { key = "" } = useParams();
  const { t } = useTranslation();
  const q = useQuery({ queryKey: ["gpu-market", key], queryFn: () => marketApi.card(key) });
  return (
    <Stack gap="xl" maw={1120}>
      <Anchor component={Link} to="/market" size="sm" fw={600}>{t("market.back")}</Anchor>
      {q.error && <Alert color="bad" variant="light" role="alert">{errorMessage(t, q.error)}</Alert>}
      {q.isPending && <Loader size="sm" />}
      {q.data && <Detail c={q.data} />}
    </Stack>
  );
}

function Detail({ c }: { c: CardDetail }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const measured = c.demand_percent === null ? null : Number(c.demand_percent);
  const [occupancy, setOccupancy] = useState<number>(Number(c.run_percent));
  const [fee, setFee] = useState<number>(Number(c.fee_percent));
  const price = c.price === null ? null : Number(c.price);
  const tariff = c.tariff_usd_per_kwh === null ? null : Number(c.tariff_usd_per_kwh);
  const buy = c.buy_usd === null ? null : Number(c.buy_usd);
  const e = economics(price, c.tdp_w, occupancy, fee, tariff, buy);
  const money = (v: number) => formatMoney(String(v), lang, Math.abs(v) < 1 ? 3 : 2);
  return (
    <Stack gap={28}>
      <Group justify="space-between" align="flex-end" wrap="wrap" gap="sm">
        <Stack gap={4}>
          <Group gap="sm">
            <Title order={1} dir="ltr">{c.name}</Title>
            {c.owned && <Badge variant="light" radius="xl">{t("market.yours")}</Badge>}
          </Group>
          <Text c="dimmed">{t("market.subtitle", { generation: t(`market.gen_${c.generation}`), vram: ltr(c.vram_gb), watts: c.tdp_w, at: ltr(c.launched) })}</Text>
        </Stack>
        {c.collected_at && <Text size="sm" c="dimmed">{t("market.read_at", { at: formatDateTime(c.collected_at, lang) })}</Text>}
      </Group>

      <RentalSummary cardKey={c.key} />

      <Title order={2}>{t("rent.host_title")}</Title>
      <section aria-label={t("market.summary")} className="mk-summary">
        <div className="mk-panel mk-hero">
          <Text size="sm" fw={600} c="dimmed">{t("market.month_net_here")}</Text>
          <span className="mk-hero-figure figure">{c.economics ? formatMoney(c.economics.month, lang) : "—"}</span>
          <Text>{c.economics?.roi_months ? t("market.pays_back_in", { count: Math.ceil(Number(c.economics.roi_months)) }) : c.buy_usd ? t("market.no_payback") : t("market.set_price_to_see")}</Text>
          {c.basis && (
            <Text size="xs" c="dimmed" mt={6}>
              {t(`market.headline_${c.basis}`, {
                run: Number(c.run_percent).toFixed(0),
                undercut: Number(c.full?.undercut_percent ?? 0).toFixed(0),
                day: c.full?.free_min ? formatMoney(String(Number(c.full.free_min) * 24), lang) : "",
                servers: c.full?.servers ?? 0,
                rented: c.full?.rented ?? 0,
              })}
              {c.basis === "clore_full" && c.full?.rented_median ? ` ${t("market.full_rented_note", { day: formatMoney(String(Number(c.full.rented_median) * 24), lang) })}` : ""}
            </Text>
          )}
          {!!c.left_out?.length && (
            <Text size="xs" c="dimmed" mt={4}>{t("market.left_out_note", { names: c.left_out.map((x) => NAMES[x] ?? x).join("، ") })}</Text>
          )}
        </div>
        <div className="mk-panel mk-facts">
          <Fact label={t("market.col_price")} value={hourPrice(c.price, lang)} note={c.basis && c.basis !== "market" ? t(`market.price_note_${c.basis}`) : t("market.price_note", { count: c.platform_count })} />
          <Fact label={t("market.demand")} value={measured === null ? "—" : ltr(`${measured.toFixed(0)}%`)}
            note={smallSample(c) && measured !== null ? t("market.small_sample", { count: c.demand_cards }) : t(c.demand_platforms.length === 1 && c.demand_platforms[0] === "clore" ? "market.demand_note_clore" : "market.demand_note_short", { count: c.demand_cards })} />
          <Fact label={t("market.buy")} value={c.buy_usd ? formatMoney(c.buy_usd, lang, 0) : "—"} note={c.buy_basis ? t(`market.buy_note_${c.buy_basis}`) : t("market.buy_none_short")} />
        </div>
      </section>

      <section aria-labelledby="calc-title" className="mk-panel mk-calc">
        <Group justify="space-between" align="baseline" wrap="wrap" gap="xs">
          <Title order={2} id="calc-title">{t("market.calc_title")}</Title>
          <Text size="sm" c="dimmed">{tariff !== null ? t("market.tariff_short", { amount: formatMoney(String(tariff), lang, 4) }) : t("market.no_tariff")}</Text>
        </Group>
        <div className="mk-calc-inputs">
          <div>
            <Group justify="space-between" mb={8}>
              <Text size="sm" fw={600}>{t("market.occupancy_label")}</Text>
              <Text size="sm" fw={700} className="figure">{ltr(`${occupancy.toFixed(0)}%`)}</Text>
            </Group>
            <Slider min={0} max={100} step={1} value={occupancy} onChange={setOccupancy} label={(v) => `${v}%`} aria-label={t("market.occupancy_label")} />
            <Text size="xs" c="dimmed" mt={8}>{t("market.occupancy_run", { run: Number(c.run_percent).toFixed(0) })}{" "}{measured === null ? t("market.occupancy_none") : t(c.demand_platforms.length === 1 && c.demand_platforms[0] === "clore" ? "market.occupancy_measured_clore" : "market.occupancy_measured", { percent: measured.toFixed(0) })}</Text>
          </div>
          <NumberInput label={t("market.fee_input")} description={t(`market.fee_note_${c.fee_basis}`)} min={0} max={90} step={0.5} decimalScale={1} value={fee} onChange={(v) => setFee(Number(v) || 0)} maw={260} />
        </div>
        {e ? (
          <>
            <div className="mk-results" aria-label={t("market.calc_title")} role="group">
              <Result label={t("market.an_hour")} value={money(e.net)} />
              <Result label={t("market.a_day")} value={money(e.day)} />
              <Result label={t("market.a_month")} value={money(e.month)} good />
              <Result label={t("market.kwh_day")} value={ltr(`${e.kwhPerDay.toFixed(2)} ${kwhUnit(lang)}`)} />
            </div>
            <Text size="xs" c="dimmed">
              {t("market.calc_breakdown", { rent: money(e.gross * 720), cut: money(e.fee * 720), power: money(e.electricity * 720) })}{" "}
              {t("market.calc_note", { watts: c.tdp_w })}
            </Text>
          </>
        ) : <Text size="sm">{price === null ? t("market.no_price_here") : t("market.no_tariff")}</Text>}
      </section>

      <Compare c={c} />

      <section className="mk-two">
        <BuyPrice c={c} />
        <History c={c} />
      </section>

      <Accordion variant="contained" radius="lg">
        <Accordion.Item value="spread">
          <Accordion.Control>{t("market.where_title")}</Accordion.Control>
          <Accordion.Panel><Spread c={c} /></Accordion.Panel>
        </Accordion.Item>
      </Accordion>
      <Text size="xs" c="dimmed" maw={900} lh={1.7}>{t("market.sources_note")}</Text>
    </Stack>
  );
}

function Fact({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="mk-fact">
      <Text size="sm" c="dimmed">{label}</Text>
      <span className="mk-fact-value figure">{value}</span>
      <Text size="xs" c="dimmed">{note}</Text>
    </div>
  );
}

function Result({ label, value, good }: { label: string; value: string; good?: boolean }) {
  return (
    <div className="mk-result">
      <Text size="xs" c="dimmed">{label}</Text>
      <span className={`mk-result-value figure${good ? " market-good" : ""}`}>{value}</span>
    </div>
  );
}

/** Each platform side by side: what renters pay there, what it keeps, and what reaches you. */
function Compare({ c }: { c: CardDetail }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const rows = PLATFORMS.map((p) => [p, c.platforms[p]] as const).filter((r): r is readonly [PlatformKey, PlatformStats] => r[1] !== null)
    .sort((a, b) => Number(b[1].net_day ?? -1e9) - Number(a[1].net_day ?? -1e9));
  if (!rows.length) return null;
  const top = Math.max(...rows.map(([, s]) => Number(s.net_day ?? 0)), 0.0001);
  const cut = (s: PlatformStats, p: PlatformKey) =>
    s.fee_basis === "host_price" ? t(`market.cut_host_${p}`)
      : s.fee_percent === null ? "—"
      : s.fee_basis === "assumed" ? t("market.cut_assumed", { percent: Number(s.fee_percent).toFixed(1) })
      : t(`market.cut_${s.fee_basis}`, { percent: Number(s.fee_percent).toFixed(1) });
  return (
    <section aria-labelledby="compare-title">
      <Title order={2} id="compare-title" mb={4}>{t("market.compare_title")}</Title>
      <Text size="sm" c="dimmed" mb="md" maw={820}>{t("market.compare_intro_short")}</Text>
      <div className="mk-panel mk-compare" role="table" aria-label={t("market.compare_title")}>
        <div role="row" className="mk-compare-row mk-compare-head">
          <span role="columnheader">{t("market.platform")}</span>
          <span role="columnheader">{t("market.c_renters")}</span>
          <span role="columnheader">{t("market.c_earn")}</span>
          <span role="columnheader">{t("market.c_rented")}</span>
          <span role="columnheader">{t("market.c_net_day")}</span>
        </div>
        {rows.map(([p, s]) => {
          const net = Number(s.net_day ?? 0);
          return (
            <div role="row" key={p} className={`mk-compare-row${p === c.best_platform ? " mk-best" : ""}`}>
              <span role="cell" className="mk-compare-name">
                <Text fw={700} span>{t(`market.pf_${p}`)}</Text>
                {p === c.best_platform && <Badge size="sm" color="good" variant="light" radius="xl">{t("market.best")}</Badge>}
                <Text size="xs" c="dimmed" component="span" className="mk-compare-cut">{cut(s, p)}</Text>
              </span>
              <span role="cell" className="figure" data-label={t("market.c_renters")}>{s.renters_pay ? hourPrice(s.renters_pay, lang) : <Text span size="sm" c="dimmed">{t("market.c_not_said")}</Text>}</span>
              <span role="cell" className="figure market-strong" data-label={t("market.c_earn")}>{hourPrice(s.you_earn, lang)}</span>
              <span role="cell" data-label={t("market.c_rented")}>
                {s.demand_week_percent !== null ? <span className="figure">{ltr(`${Number(s.demand_week_percent).toFixed(0)}%`)}</span>
                  : <Text span size="sm" c="dimmed">{t("market.c_not_said")}</Text>}
              </span>
              <span role="cell" className="mk-compare-net" data-label={t("market.c_net_day")}>
                <span className="figure market-good market-strong">{s.net_day ? formatMoney(s.net_day, lang) : "—"}</span>
                <span className="thin-meter mk-net-meter" aria-hidden><span style={{ inlineSize: `${Math.max(0, (net / top) * 100)}%` }} /></span>
              </span>
            </div>
          );
        })}
      </div>
      <Text size="xs" c="dimmed" mt={8} maw={900} lh={1.7}>{t("market.compare_note")}</Text>
    </section>
  );
}

function BuyPrice({ c }: { c: CardDetail }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  const { can } = useAuth();
  const qc = useQueryClient();
  const [value, setValue] = useState(c.buy_basis === "owner" && c.buy_usd ? c.buy_usd : "");
  const done = () => { void qc.invalidateQueries({ queryKey: ["gpu-market"] }); };
  const plain = normalizeAmount(value); // Arabic digits, «٫» or a lone comma read as the plain number
  const save = useMutation({ mutationFn: () => marketApi.setPrice(c.key, plain), onSuccess: done });
  const reset = useMutation({ mutationFn: () => marketApi.resetPrice(c.key), onSuccess: () => { setValue(""); done(); } });
  const valid = DECIMAL_RE.test(plain) && Number(plain) > 0;
  const u = c.used;
  const span = u && u.low !== null && u.high !== null && u.high > u.low ? u : null;
  // The range bar: the middle of sales against a scale running 10% past both ends.
  const lo = span ? span.low! * 0.9 : 0, hi = span ? span.high! * 1.1 : 1;
  const at = (v: number) => `${((v - lo) / (hi - lo)) * 100}%`;
  return (
    <div className="mk-panel mk-buy">
      <Title order={3}>{t("market.buy")}</Title>
      <Group gap="sm" align="baseline" wrap="wrap">
        <span className="mk-fact-value figure">{c.buy_usd ? formatMoney(c.buy_usd, lang, 0) : "—"}</span>
        <Text size="sm" c="dimmed">
          {c.buy_basis === "owner" ? t("market.buy_owner")
            : u?.basis === "sold_median" ? t("market.used_sold_short", { sales: u.sales })
            : u ? t("market.used_lowest_short") : c.buy_basis === "msrp" ? t("market.buy_msrp") : t("market.buy_none")}
        </Text>
      </Group>
      {span && (
        <div className="mk-range" aria-hidden>
          <div className="mk-range-track">
            <span className="mk-range-band" style={{ insetInlineStart: at(span.low!), insetInlineEnd: `calc(100% - ${at(span.high!)})` }} />
            <span className="mk-range-mark" style={{ insetInlineStart: at(span.usd) }} />
          </div>
          <div className="mk-range-ends"><span className="figure">{formatMoney(String(span.low), lang, 0)}</span><span>{t("market.most_sales")}</span><span className="figure">{formatMoney(String(span.high), lang, 0)}</span></div>
        </div>
      )}
      {u && (
        <Text size="xs" c="dimmed">
          <Anchor href={u.source} target="_blank" rel="noreferrer" size="xs">{t(`market.used_source_${u.basis}`, { at: u.as_of })}</Anchor>
          {c.msrp_usd ? ` ${t("market.launch_was", { amount: formatMoney(String(c.msrp_usd), lang, 0) })}` : ""}
        </Text>
      )}
      {can("edit_operations") && (
        <Group gap="xs" align="flex-end" wrap="wrap">
          <TextInput label={t("market.buy_set")} w={170} dir="ltr" inputMode="decimal" value={value} onChange={(e) => setValue(e.currentTarget.value.trim())} />
          <Button disabled={!valid} loading={save.isPending} onClick={() => save.mutate()}>{t("common.save")}</Button>
          {c.buy_basis === "owner" && <Button variant="subtle" loading={reset.isPending} onClick={() => reset.mutate()}>{t("market.buy_reset")}</Button>}
        </Group>
      )}
      {(save.error || reset.error) && <Alert color="bad" variant="light" role="alert">{errorMessage(t, (save.error ?? reset.error)!)}</Alert>}
    </div>
  );
}

function History({ c }: { c: CardDetail }) {
  const { t } = useTranslation();
  const days = [...new Set(c.history.map((h) => h.day))].sort();
  const rows = days.map((day) => {
    const row: Record<string, string | number | null> = { day: day.slice(5) };
    for (const h of c.history.filter((x) => x.day === day)) row[h.platform] = h.median === null ? null : Number(h.median);
    return row;
  });
  const shown = PLATFORMS.filter((p) => c.history.some((h) => h.platform === p && h.median !== null));
  return (
    <div className="mk-panel mk-history">
      <Title order={3}>{t("market.history_title")}</Title>
      {days.length < 2 || !shown.length ? (
        <div className="mk-empty">{t("market.history_short", { count: days.length })}</div>
      ) : (
        <>
          <Group gap="md">
            {shown.map((p) => (
              <Group key={p} gap={6} wrap="nowrap"><span aria-hidden style={{ inlineSize: 12, blockSize: 3, background: COLORS[p], borderRadius: 2 }} /><Text size="xs">{t(`market.pf_${p}`)}</Text></Group>
            ))}
          </Group>
          <div dir="ltr" style={{ inlineSize: "100%", blockSize: 200 }}>
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={rows}>
                <CartesianGrid vertical={false} stroke="var(--rule)" />
                <XAxis dataKey="day" tick={axis} tickLine={false} axisLine={{ stroke: "var(--rule)" }} minTickGap={24} />
                <YAxis tick={axis} tickLine={false} axisLine={false} width={52} tickFormatter={(v: number) => `$${v.toFixed(2)}`} domain={["auto", "auto"]} />
                <Tooltip formatter={(v) => `$${Number(v).toFixed(3)}`} contentStyle={{ background: "var(--surface)", border: "1px solid var(--rule)", borderRadius: 10, color: "var(--ink)" }} />
                {shown.map((p) => <Line key={p} type="monotone" dataKey={p} name={t(`market.pf_${p}`)} stroke={COLORS[p]} strokeWidth={2} dot={{ r: 3 }} connectNulls />)}
              </LineChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </div>
  );
}

/** The raw spread per platform, kept out of the way until asked for. */
function Spread({ c }: { c: CardDetail }) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language as Language;
  return (
    <>
      <Table.ScrollContainer minWidth={820}>
        <Table verticalSpacing="sm" aria-label={t("market.where_title")}>
          <Table.Thead><Table.Tr>
            <Table.Th>{t("market.platform")}</Table.Th><Table.Th style={num}>{t("market.offers")}</Table.Th>
            <Table.Th style={num}>{t("market.p_min")}</Table.Th><Table.Th style={num}>{t("market.p_usual")}</Table.Th><Table.Th style={num}>{t("market.p_median")}</Table.Th><Table.Th style={num}>{t("market.p_max")}</Table.Th>
            <Table.Th>{t("market.countries")}</Table.Th>
          </Table.Tr></Table.Thead>
          <Table.Tbody>
            {PLATFORMS.map((p) => {
              const s = c.platforms[p];
              return (
                <Table.Tr key={p}>
                  <Table.Td><Text fw={600} size="sm">{t(`market.pf_${p}`)}</Text><Text size="xs" c="dimmed">{t(`market.pf_${p}_what`)}</Text></Table.Td>
                  {!s ? <Table.Td colSpan={6}><Text size="sm" c="dimmed">{t("market.not_on_platform")}</Text></Table.Td> : <>
                    <Table.Td style={num}>{p === "nosana" ? "—" : ltr(`${s.gpus}${s.capped ? "+" : ""}`)}</Table.Td>
                    <Table.Td style={num}>{p === "nosana" && s.host ? hourPrice(s.host.min, lang) : hourPrice(s.min, lang)}</Table.Td>
                    <Table.Td style={num}>{s.p25 && s.p75 && s.p25 !== s.p75 ? `${hourPrice(s.p25, lang)} – ${hourPrice(s.p75, lang)}` : "—"}</Table.Td>
                    <Table.Td style={num} fw={700}>{hourPrice(p === "nosana" ? s.you_earn : s.median, lang)}</Table.Td>
                    <Table.Td style={num}>{p === "nosana" && s.host ? hourPrice(s.host.max, lang) : hourPrice(s.max, lang)}</Table.Td>
                    <Table.Td><Text size="xs">{Object.entries(s.countries).map(([cc, count]) => `${cc} ${count}`).join("، ") || "—"}</Text></Table.Td>
                  </>}
                </Table.Tr>
              );
            })}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
      <Text size="xs" c="dimmed" mt={4}>{t("market.where_note")}</Text>
    </>
  );
}
