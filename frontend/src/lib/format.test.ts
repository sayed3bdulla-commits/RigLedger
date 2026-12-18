import { describe, expect, it } from "vitest";

import { sumDecimals } from "../api/partners";
import { formatMoney, listText } from "./format";

describe("decimal helpers", () => {
  it("sums decimal strings exactly", () => {
    expect(sumDecimals(["33.333333", "33.333333", "33.333334"], 6)).toBe("100");
    expect(sumDecimals(["0.1", "0.2"])).toBe("0.3"); // floats would give 0.30000000000000004
  });

  it("formats money from strings with Western digits in Arabic", () => {
    expect(formatMoney("1234.5", "ar")).toMatch(/1,234\.50/);
  });

  it("joins a list in the reader's language, not with a hard-coded Arabic comma", () => {
    expect(listText(["BTC", "ETH", "CLORE"], "en")).toBe("BTC, ETH and CLORE");
    expect(listText(["BTC", "ETH"], "ar")).toBe("BTC وETH");
    expect(listText(["BTC"], "ar")).toBe("BTC");
  });
});
