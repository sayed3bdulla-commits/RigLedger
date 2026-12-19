// Test data for the overview page's tests, shaped as the API contracts (spec.md, api/*.ts).
import type { OverviewData } from "../../api/overview";
import type { MonthlyDues, Statement } from "../../api/partners";
import type { Overview, Project } from "../../api/project";
import { makeMe, type Handler } from "../../test/utils";

export const ok = (body: unknown): Handler => () => ({ status: 200, body });

export function overviewData(over: Partial<OverviewData> = {}): OverviewData {
  return {
    kind: "gpu", as_of: "2026-12-17T09:00:00Z", today: "2026-12-17",
    me: { partner_id: null, name: null },
    hero: {
      month: { revenue: "1250.40000000", electricity: "180.25000000", net: "1032.15000000", mine: null, unassigned_net: "0" },
      recovery: {
        capital: "10000.00000000", recovered: "4250.00000000", remaining: "5750.00000000", recovered_pct: "42.5",
        days_left: 120, avg_daily: "47.91666667", mine: null,
      },
      lifetime: { revenue: "5100.00000000", electricity: "850.00000000", net: "4250.00000000", since: "2026-10-01", mine: null, unassigned_net: "0" },
      open_due: "21.00000000", open_count: 1,
    },
    kpis: { per_hour: "2.12500000", per_day: "51.00000000", last_24h: "49.80000000", last_7d: "331.10000000", online: 3, machines: 4, estimate: false },
    pulse: {
      days: [
        { day: "2026-12-11", revenue: "48.00", electricity: "6.00", net: "42.00" },
        { day: "2026-12-12", revenue: "47.00", electricity: "6.00", net: "41.00" },
        { day: "2026-12-13", revenue: "50.00", electricity: "6.00", net: "44.00" },
        { day: "2026-12-14", revenue: "46.00", electricity: "6.00", net: "40.00" },
        { day: "2026-12-15", revenue: "49.00", electricity: "6.00", net: "43.00" },
        { day: "2026-12-16", revenue: "51.10", electricity: "6.00", net: "45.10" },
        { day: "2026-12-17", revenue: "40.00", electricity: "5.00", net: "35.00" },
      ],
      balance: { usd: "312.40000000", parts: [{ platform: "clore", usd: "312.40000000", read_at: "2026-12-17T08:55:00Z" }] },
    },
    fleet: [
      { key: "card:1", device_id: 1, name: "Rig-A", source: "clore", state: "rented", per_hour: "0.95000000", since: "2026-12-10T00:00:00Z" },
      { key: "card:2", device_id: 1, name: "Rig-B", source: "mining", state: "mining", per_hour: "0.42000000", since: null },
      { key: "card:3", device_id: 2, name: "Rig-C", source: "salad", state: "salad", per_hour: "0.75500000", since: null },
      { key: "card:4", device_id: 3, name: "Rig-D", source: "none", state: "stopped", per_hour: null, since: "2026-12-17T06:00:00Z" },
    ],
    projections: {
      day: "51.00000000", month: "1530.00000000", net_day: "45.00000000",
      top: { key: "card:1", name: "Rig-A", per_day: "22.80000000" },
    },
    ...over,
  };
}

const partner = (id: number, name: string, extra: Partial<Statement["partners"][number]> = {}): Statement["partners"][number] => ({
  id, name, revenue: "600.00000000", fees: "0", electricity: "90.00000000", expenses: "0", net: "510.00000000",
  paid: "100.00000000", owed: "410.00000000", contributed: "6000", unconfirmed: false, projects: [], ...extra,
});

/** «هذا الشهر»: a month's view as the server sends it (SIM-12): paid / owed are the month's own,
 *  all_paid / all_owed the all-time ones. */
export function statement(over: Partial<Statement> = {}): Statement {
  return {
    from: "2026-12-01", to: "2026-12-17",
    partners: [
      partner(1, "أحمد", { paid: "0", due: "510", all_paid: "100.00000000", all_owed: "410.00000000", month: { due_usd: "510", paid_usd: "0", open_usd: "510", status: "running", paid_on: null, payment_id: null, lines: [] } }),
      partner(2, "سارة", {
        revenue: "400.00000000", electricity: "60.00000000", net: "-12.50000000", owed: "-12.50000000", contributed: "4000",
        paid: "0", due: "-12.5", all_paid: "100.00000000", all_owed: "-12.50000000",
        month: { due_usd: "-12.5", paid_usd: "0", open_usd: "-12.5", status: "running", paid_on: null, payment_id: null, lines: [] },
      }),
    ],
    totals: { revenue: "1000", fees: "0", electricity: "150", expenses: "0", net: "497.5", paid: "0", owed: "497.5", contributed: "10000",
      due: "497.5", all_paid: "200", all_owed: "397.5" },
    projects: [{
      id: 7, name: "RTX 3090", capital_usd: "10000",
      partners: [{ id: 1, name: "أحمد", percent: "60", contributed_usd: "6000" }, { id: 2, name: "سارة", percent: "40", contributed_usd: "4000" }],
    }],
    electricity: [{ project_id: 7, project: "RTX 3090", kwh: "300", cost_usd: "150", per_partner_usd: "75", partners: 2, paid_usd: "120", due_usd: "30.00000000" }],
    electricity_payments: [],
    month: { month: "2026-12", running: true, earlier_open_usd: "21" },
    ...over,
  };
}

const dueLine = (id: number, name: string, month: string, extra: Record<string, unknown>) => ({
  id, name, month, net_usd: "0", price_diff_usd: "0", profit_usd: "0", lines: [], due_usd: "0", paid_usd: "0", open_usd: "0",
  status: "open", paid_on: null, payment_id: null, running: false, due_on: "2026-12-01", payments: [], ...extra,
});

/** December runs; November ended with Sara's $21.00 still open and Ahmad paid. */
export function dues(over: Partial<MonthlyDues> = {}): MonthlyDues {
  return {
    kind: "gpu", today: "2026-12-17", running: "2026-12", open_count: 1, open_usd: "21.00",
    months: [
      {
        month: "2026-12", running: true, from: "2026-12-01", to: "2026-12-31", due_on: "2027-01-01", days_left: 15, total_due_usd: "497.50", total_open_usd: "0",
        partners: [
          dueLine(1, "أحمد", "2026-12", { profit_usd: "510.00", due_usd: "510.00", open_usd: "510.00", status: "running", running: true, due_on: "2027-01-01" }),
          dueLine(2, "سارة", "2026-12", { profit_usd: "-12.50", due_usd: "-12.50", open_usd: "-12.50", status: "running", running: true, due_on: "2027-01-01" }),
        ],
        electricity: [],
      },
      {
        month: "2026-11", running: false, from: null, to: "2026-11-30", due_on: "2026-12-01", days_left: -16, total_due_usd: "82.00", total_open_usd: "21.00",
        partners: [
          dueLine(1, "أحمد", "2026-11", { profit_usd: "61.00", due_usd: "61.00", paid_usd: "61.00", status: "paid", paid_on: "2026-12-01", payment_id: 9 }),
          dueLine(2, "سارة", "2026-11", { profit_usd: "21.00", due_usd: "21.00", open_usd: "21.00" }),
        ],
        electricity: [],
      },
    ],
    ...over,
  } as MonthlyDues;
}

const flow = { rental: "0", mining: "0", revenue: "0", fees: "0", electricity: "0", expenses: "0", net: "0", estimated_revenue: "0", expenses_by_category: {} };

export function project(id: number, name: string, amounts: [number, string, string][], over: Partial<Project> = {}): Project {
  const capital = amounts.reduce((s, [, , a]) => s + Number(a), 0);
  return {
    id, name, capital_usd: String(capital),
    partners: amounts.map(([pid, pname, amount]) => ({
      id: pid, code: `P${pid}`, name: pname, contributed_usd: amount, percent: String((Number(amount) / capital) * 100),
      net_usd: "0", estimated_usd: "0", paid_out_usd: "0", balance_usd: "0",
    })),
    all_time: flow, month: flow, recovered_percent: "0", rigs: [], device_ids: [], card_ids: [], has_history: true,
    ...over,
  };
}

export function projects(list: Project[] = [project(7, "RTX 3090", [[1, "أحمد", "6000"], [2, "سارة", "4000"]])], over: Partial<Overview> = {}): Overview {
  const totals = new Map<number, { id: number; name: string; contributed: number }>();
  for (const p of list) for (const x of p.partners) {
    const row = totals.get(x.id) ?? { id: x.id, name: x.name, contributed: 0 };
    row.contributed += Number(x.contributed_usd);
    totals.set(x.id, row);
  }
  return {
    projects: list, capital_usd: String(list.reduce((s, p) => s + Number(p.capital_usd), 0)), all_time: flow, month: flow,
    partners: [...totals.values()].map((x) => ({ id: x.id, name: x.name, contributed_usd: String(x.contributed), net_usd: "0", paid_out_usd: "0", balance_usd: "0" })),
    assignable: [], unassigned: [], has_tariff: true,
    ...over,
  };
}

/** Every request the page makes on the GPU side, answered; `extra` adds or replaces routes. */
export function pageRoutes(role: Parameters<typeof makeMe>[0], extra: Record<string, Handler> = {}): Record<string, Handler> {
  return {
    "GET /api/auth/me": ok(makeMe(role)),
    "GET /api/overview?kind=gpu": ok(overviewData()),
    "GET /api/partners/statement?kind=gpu&preset=this_month": ok(statement()),
    "GET /api/dues?kind=gpu": ok(dues()),
    "GET /api/projects?kind=gpu": ok(projects()),
    ...extra,
  };
}
