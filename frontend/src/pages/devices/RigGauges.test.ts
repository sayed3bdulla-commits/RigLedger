import { afterEach, describe, expect, it } from "vitest";

import { applyPanelSettings, panelZone } from "../../lib/panel";
import { historyTime } from "./RigGauges";

const zone = panelZone();
afterEach(() => { applyPanelSettings({ timezone: zone }); });

describe("readings history axis", () => {
  it("shows times in the panel's zone, with Western digits in Arabic too", () => {
    applyPanelSettings({ timezone: "Asia/Bahrain" });
    const at = new Date("2026-12-19T09:05:00Z");
    expect(historyTime("en", false).format(at)).toMatch(/^12:05/);
    const ar = historyTime("ar", false).format(at);
    expect(ar).toMatch(/12:05/);
    expect(ar).not.toMatch(/[٠-٩]/);
  });
});
