import { describe, expect, it } from "vitest";

import { isModel, modelKey, sameModel } from "../../api/salad";
import { points, RENTAL } from "./fixtures";
import { bestOptions, chartRows, clorePrice, historyShort, powerDay } from "./shared";

describe("card names against Salad's", () => {
  it("finds the same card whoever wrote the name, and never a Ti, SUPER or laptop one for it", () => {
    expect(modelKey("NVIDIA GeForce RTX 4070 Ti SUPER 16GB")).toEqual({ series: "rtx", number: "4070", variants: "super+ti" });
    expect(sameModel("RTX 3060", "NVIDIA GeForce RTX 3060")).toBe(true);
    expect(sameModel("Rig 3060", "NVIDIA GeForce RTX 3060")).toBe(true); // no series given
    expect(sameModel("RTX A5000", "NVIDIA GeForce RTX A5000")).toBe(true);
    expect(sameModel("RTX 3060 Ti", "NVIDIA GeForce RTX 3060")).toBe(false);
    expect(sameModel("RTX 4090", "NVIDIA GeForce RTX 4090 Laptop GPU")).toBe(false);
    expect(sameModel("RX 9070 XT", "AMD Radeon RX 9070 XT")).toBe(true);
    expect(sameModel("GTX 1660", "NVIDIA GeForce GTX 1660 SUPER")).toBe(false);
    expect(sameModel("", "")).toBe(false);
    expect(isModel({ name: "x", display_name: "NVIDIA RTX 3060 " }, "RTX 3060")).toBe(true);
  });
});

describe("the best option for a card", () => {
  it("works out a day and 30 days, before and after electricity", () => {
    const power = powerDay(350, 0.1)!; // 8.4 kWh at $0.10
    expect(power).toBeCloseTo(0.84, 10);
    const { options, best } = bestOptions({ saladHour: 0.1, cloreHour: 0.2, powerDay: power });
    expect(best).toBe("clore");
    expect(options.map((o) => o.key)).toEqual(["salad", "clore"]); // renting only: no mining row
    const [salad, clore] = options;
    expect(salad.grossDay).toBeCloseTo(2.4, 10);
    expect(salad.netDay).toBeCloseTo(1.56, 10);
    expect(salad.net30).toBeCloseTo(46.8, 10);
    expect(clore.gross30).toBeCloseTo(144, 10);
    expect(clore.net30).toBeCloseTo(118.8, 10);
  });

  it("takes Clore's host fee off its price before choosing the best", () => {
    const rates = { saladHour: 0.1, cloreHour: 0.105, powerDay: 0.4 };
    expect(bestOptions(rates).best).toBe("clore"); // no fee known: the list price
    const { options, best } = bestOptions({ ...rates, cloreFee: 10 });
    expect(options[1].grossDay).toBeCloseTo(2.268, 10); // 0.105 x 24 x 0.9
    expect(options[1].netDay).toBeCloseTo(1.868, 10);
    expect(best).toBe("salad");
  });

  it("keeps a missing figure missing, and still names the best without electricity", () => {
    const { options, best, allLose } = bestOptions({ saladHour: 0.1, cloreHour: null, powerDay: null });
    expect(options[1]).toEqual({ key: "clore", grossDay: null, netDay: null, gross30: null, net30: null });
    expect(options[0].netDay).toBeNull();
    expect([best, allLose]).toEqual(["salad", false]);
    expect(bestOptions({ saladHour: null, cloreHour: null, powerDay: 1 }).best).toBeNull();
  });

  it("calls nothing the best when every option loses", () => {
    expect(bestOptions({ saladHour: 0.01, cloreHour: 0.02, powerDay: 1 })).toMatchObject({ best: null, allLose: true });
  });

  it("knows the electricity only with both the power and the price", () => {
    expect(powerDay(null, 0.1)).toBeNull();
    expect(powerDay(170, null)).toBeNull();
    expect(powerDay(170, 0)).toBe(0);
  });

  it("reads Clore's price of a card, and none when Clore lists it nowhere", () => {
    expect(clorePrice(RENTAL.cards[0])).toBe("0.05");
    expect(clorePrice(RENTAL.cards[2])).toBeNull();
    expect(clorePrice(undefined)).toBeNull();
  });
});

describe("the demand chart's bars", () => {
  it("leaves a gap as wide as the missing readings", () => {
    const rows = chartRows(points([6, 5, 2, 1]), "24h");
    expect(rows.map((r) => r.pct)).toEqual([94, 94, null, null, 94, 94]);
    expect(rows[2]).toEqual({ at: null, pct: null, tier: null, avg: null, top25: null });
    expect(chartRows(points([2.05, 1]), "7d")).toHaveLength(2); // a reading a few minutes late is no gap
  });

  it("counts missing days on the long ranges", () => {
    const at = (day: string) => ({ ...points([0])[0], at: `${day}T20:00:00Z` });
    expect(chartRows([at("2026-12-01"), at("2026-12-02"), at("2026-12-05")], "180d")).toHaveLength(5);
  });

  it("knows when the kept history is shorter than the range", () => {
    expect(historyShort(points([23.5, 1]), "24h")).toBe(false);
    expect(historyShort(points([23.5, 1]), "7d")).toBe(true);
    expect(historyShort([], "24h")).toBe(true);
  });
});
