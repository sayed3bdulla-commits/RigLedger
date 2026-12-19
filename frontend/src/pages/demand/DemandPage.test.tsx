import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { DemandModel, DemandPoint } from "../../api/salad";
import { makeMe, mockApi, renderApp, type Handler } from "../../test/utils";
import { CARDS, history, MODELS, points, RENTAL } from "./fixtures";

const ok = (body: unknown): Handler => () => ({ status: 200, body });
const demandUrl = (m: DemandModel, range: string) => `/api/salad/demand?gpu=${encodeURIComponent(m.name)}&range=${range}`;
const [M3060, M5090, , M4090] = MODELS;

function routes(over: Record<string, Handler> = {}, list: DemandPoint[] = points([3, 2, 1])) {
  const demand = Object.fromEntries(MODELS.flatMap((m) =>
    ["24h", "7d", "30d", "180d", "365d"].map((r) => [`GET ${demandUrl(m, r)}`, ok(history(m, list))])));
  return {
    "GET /api/auth/me": ok(makeMe("viewer")),
    "GET /api/salad/demand/models": ok(MODELS),
    "GET /api/gpu-market/rental": ok(RENTAL),
    "GET /api/gpu-market": ok(CARDS),
    ...demand, ...over,
  };
}
const kpi = (name: string) => screen.getByRole("group", { name });
/** The figure of a KPI card, without the direction marks around it. */
const figure = (name: string) => kpi(name).querySelector(".gp-kpi-value")!.textContent!.replace(/[⁦⁩]/g, "");
const option = (name: string) => screen.getByRole("row", { name });
const cells = (name: string) => within(option(name)).getAllByRole("cell").map((c) => c.textContent!.replace(/[⁦⁩]/g, ""));
const choose = async (name: string) => {
  await userEvent.click(screen.getAllByLabelText("الكرت").find((e) => e.tagName === "INPUT")!);
  await userEvent.click(await screen.findByRole("option", { name, hidden: true }), { pointerEventsCheck: 0 });
};
const ready = () => screen.findByRole("row", { name: "Salad" });

describe("GPU demand page", () => {
  beforeEach(() => localStorage.clear());

  it("opens on the first card we own with what Salad and Clore pay for it, and no mining estimate", async () => {
    const calls = mockApi(routes());
    await renderApp("/market");
    expect(await screen.findByRole("heading", { level: 1, name: "اعرف ربح الكرت قبل تشغيله" })).toBeInTheDocument();
    await ready();
    expect(figure("متوسط Salad")).toBe("$0.032");
    expect(figure("أعلى 25% Salad")).toBe("$0.050");
    expect(figure("الطلب الآن")).toBe("94/100");
    expect(within(kpi("الطلب الآن")).getByText("مرتفع")).toBeInTheDocument();
    expect(figure("تأجير Clore")).toBe("$0.050"); // the RTX 3060's, not the 3060 Ti's $0.80
    // The hashrate calculator and everything it fed are gone (the owner, round 5).
    expect(screen.queryByRole("group", { name: "التعدين" })).not.toBeInTheDocument();
    expect(screen.queryByRole("row", { name: "التعدين" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "تعديل الحساب" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.url.startsWith("/api/mining-calculator") || c.url.startsWith("/api/devices"))).toBe(false);
    expect(calls.some((c) => c.url === demandUrl(M3060, "7d"))).toBe(true);
    expect(calls.every((c) => c.method === "GET")).toBe(true);
  });

  it("asks for another card's demand when it is chosen, and changes every figure with it", async () => {
    const calls = mockApi(routes());
    await renderApp("/market");
    await ready();
    await choose("NVIDIA RTX 4090 Laptop");
    expect(figure("متوسط Salad")).toBe("$0.061");
    expect(within(kpi("الطلب الآن")).getByText("متوسط")).toBeInTheDocument();
    // Clore's RTX 4090 says nothing about a laptop card.
    expect(figure("تأجير Clore")).toBe("—");
    await waitFor(() => expect(calls.filter((c) => c.url.startsWith("/api/salad/demand?")).map((c) => c.url))
      .toEqual([demandUrl(M3060, "7d"), demandUrl(MODELS[2], "7d")]));
  });

  it("shows a low tier in its word, and a card Clore doesn't price as a dash", async () => {
    const low = { ...M5090, tier: "low" as const, demand_pct: "3.4" };
    mockApi(routes({ "GET /api/salad/demand/models": ok([low]) }));
    await renderApp("/market");
    await ready();
    expect(figure("الطلب الآن")).toBe("3/100");
    expect(within(kpi("الطلب الآن")).getByText("منخفض")).toBeInTheDocument();
    expect(within(kpi("تأجير Clore")).getByText("لا سعر له اليوم")).toBeInTheDocument();
    // The catalogue has no power figure for this card: the net stays unknown, and nothing asks to type one.
    expect(screen.getByText("لا تُعرف قدرة هذا الكرت أو سعر الكهرباء، فالصافي غير معروف.")).toBeInTheDocument();
    expect(cells("Salad")[1]).toBe("—قبلها $5.69");
  });

  it("compares Salad and Clore before and after the card's electricity and marks the best", async () => {
    mockApi(routes());
    await renderApp("/market");
    await ready();
    // 170 W for a day at $0.10 is $0.408. Salad $0.0322 x 24 = $0.77; Clore $0.05 x 24 less its 10% = $1.08.
    expect(cells("Salad").slice(1)).toEqual(["$0.36قبلها $0.77", "$10.94قبلها $23.18"]);
    expect(cells("Clore").slice(1)).toEqual(["$0.67قبلها $1.08", "$20.16قبلها $32.40"]);
    expect(within(option("Clore")).getByText("الأفضل الآن")).toBeInTheDocument();
    expect(screen.getAllByText("الأفضل الآن")).toHaveLength(1);
    expect(cells("Clore")[0]).toBe("Cloreالأفضل الآنبعد عمولة Clore 10%");
    expect(document.querySelector(".dm-power")!.textContent!.replace(/[⁦⁩]/g, "")).toMatch(/^الكهرباء \$0\.41 في اليوم: 170 واط × \$0\.10/);
    expect(figure("تأجير Clore")).toBe("$0.050"); // the price itself stays as Clore lists it
    expect(document.querySelector(".dm-best")).toHaveTextContent("تقديري");
  });

  it("says the Clore figure is before its fee when the fee isn't known", async () => {
    mockApi(routes({ "GET /api/gpu-market": () => ({ status: 503, body: { detail: "unavailable" } }) }));
    await renderApp("/market");
    await ready();
    expect(cells("Clore")[0]).toBe("Cloreالأفضل الآنقبل عمولة Clore");
    expect(cells("Clore")[1]).toContain("قبلها $1.20");
  });

  it("reads each range from the stored history and says where a short record starts", async () => {
    // jsdom lays nothing out: the chart needs a size to draw its bars in.
    const size = vi.spyOn(Element.prototype, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 720, 260));
    const calls = mockApi(routes({}, points([23.5, 22.5, 1])));
    await renderApp("/market");
    await ready();
    const chart = await screen.findByRole("img", { name: /NVIDIA RTX 3060/ });
    expect(chart.querySelectorAll(".recharts-bar-rectangle path")).toHaveLength(3); // 3 readings, the gap empty
    // The gap breaks both rate lines in two.
    const lines = [...chart.querySelectorAll(".recharts-line-curve")].map((l) => l.getAttribute("d")!.match(/M/g)!.length);
    expect(lines).toEqual([2, 2]);
    // The last reading stands alone after the gap: a dot on each line shows it.
    expect(chart.querySelectorAll(".recharts-line-dots circle")).toHaveLength(2);
    size.mockRestore();
    expect(screen.getByText("السجل يبدأ من أول قراءة حفظتها اللوحة.")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "24 ساعة" }));
    await waitFor(() => expect(calls.some((c) => c.url === demandUrl(M3060, "24h"))).toBe(true));
    await screen.findByRole("img", { name: /NVIDIA RTX 3060/ });
    expect(screen.queryByText("السجل يبدأ من أول قراءة حفظتها اللوحة.")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("radio", { name: "6 أشهر" }));
    await waitFor(() => expect(calls.some((c) => c.url === demandUrl(M3060, "180d"))).toBe(true));
  });

  it("no longer lists today's rental prices, and opens the card's own page from the Clore figure", async () => {
    const calls = mockApi(routes());
    await renderApp("/market");
    await ready();
    expect(screen.queryByText("أسعار التأجير اليوم")).not.toBeInTheDocument();
    await userEvent.click(within(kpi("تأجير Clore")).getByRole("link", { name: "أسعار المنصات بالتفصيل" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/gpu-market/rtx3060")).toBe(true));
  });

  it("says so when Salad's list was never read", async () => {
    mockApi(routes({ "GET /api/salad/demand/models": ok([]) }));
    await renderApp("/market");
    expect(await screen.findByText("لم تُقرأ قائمة Salad بعد. تقرأها اللوحة كل ساعة.")).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "متوسط Salad" })).not.toBeInTheDocument();
  });

  it("says the cards' figures couldn't be read rather than calling the power unknown", async () => {
    mockApi(routes({ "GET /api/gpu-market": () => ({ status: 500, body: { detail: "boom" } }) }));
    await renderApp("/market");
    await ready();
    expect(await screen.findByText("تعذّرت قراءة قدرة الكروت وسعر الكهرباء، فالصافي غير معروف الآن.")).toBeInTheDocument();
    expect(screen.queryByText(/لا تُعرف قدرة هذا الكرت/)).not.toBeInTheDocument();
    expect(screen.getAllByRole("alert").length).toBeGreaterThan(0);
  });

  it("names the latest demand tier in the chart's accessible name", async () => {
    mockApi(routes());
    await renderApp("/market");
    await ready();
    expect(await screen.findByRole("img", { name: /آخر طلب \d+\/100، (مرتفع|متوسط|منخفض)\.$/ })).toBeInTheDocument();
  });

  it("opens the card named in the address", async () => {
    mockApi(routes());
    await renderApp(`/market?gpu=${encodeURIComponent(M4090.name)}`);
    await ready();
    expect(figure("متوسط Salad")).toBe("$0.200");
  });
});

describe("the market on the ASIC side", () => {
  beforeEach(() => localStorage.clear());

  it.each(["/market", "/market/rtx3060", "/calculator"])("is not in the menu, and %s goes to the overview asking nothing of it", async (path) => {
    localStorage.setItem("panel-section", "asic");
    const calls = mockApi(routes());
    await renderApp(path);
    expect(await screen.findByRole("link", { name: "نظرة عامة" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "السوق والطلب" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { level: 1, name: "اعرف ربح الكرت قبل تشغيله" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.url.startsWith("/api/salad") || c.url.startsWith("/api/gpu-market") || c.url.startsWith("/api/mining-calculator"))).toBe(false);
  });

  it("comes back in the menu on the graphics-card side", async () => {
    mockApi(routes());
    await renderApp("/market");
    expect(await screen.findByRole("link", { name: "السوق والطلب" })).toBeInTheDocument();
  });
});
