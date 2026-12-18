import { describe, expect, it } from "vitest";

import { arabicReason } from "./serverReasons";

describe("arabicReason", () => {
  it("translates what a form can run into, including a figure inside the message", () => {
    expect(arabicReason("password must not contain the username")).toBe("يجب ألا تحتوي كلمة السر على اسم المستخدم.");
    expect(arabicReason("password must be at least 12 characters")).toBe("يجب ألا تقل كلمة السر عن 12 حرفًا.");
    expect(arabicReason("Miner-X belongs to the other section of the panel")).toBe("Miner-X يتبع القسم الآخر من اللوحة.");
  });

  it("keeps a reason it doesn't know, so nothing is hidden", () => {
    expect(arabicReason("something new happened")).toBe("something new happened");
  });
});
