import { afterEach, describe, expect, it } from "vitest";

import { applyPanelSettings, DEFAULT_CURRENCY } from "./panel";
import { arabicReason } from "./serverReasons";

const SAR = {
  code: "SAR", name_en: "Saudi riyals", name_ar: "الريال السعودي", symbol_en: "SR", symbol_ar: "ر.س",
  decimals: 2, subunit_en: "halalas", subunit_ar: "هللة",
};

describe("arabicReason", () => {
  afterEach(() => { applyPanelSettings({ local_currency: DEFAULT_CURRENCY }); });

  it("translates what a form can run into, including a figure inside the message", () => {
    expect(arabicReason("password must not contain the username")).toBe("يجب ألا تحتوي كلمة السر على اسم المستخدم.");
    expect(arabicReason("password must be at least 12 characters")).toBe("يجب ألا تقل كلمة السر عن 12 حرفًا.");
    expect(arabicReason("Miner-X belongs to the other section of the panel")).toBe("Miner-X يتبع القسم الآخر من اللوحة.");
  });

  it("keeps a reason it doesn't know, so nothing is hidden", () => {
    expect(arabicReason("something new happened")).toBe("something new happened");
  });

  it("knows the local-currency refusals as the server words them now, with the install's currency", () => {
    applyPanelSettings({ local_currency: SAR });
    expect(arabicReason("the currency is USD or the local currency")).toBe("العملة دولار أو ريال.");
    expect(arabicReason("no rate is stored for the local currency, so a bill in it can't be turned into USD"))
      .toBe("لا يوجد سعر صرف مخزَّن للريال، فلا يمكن تحويل الفاتورة إلى دولار.");
    expect(arabicReason("no rate is stored for the local currency, so a price in it can't be turned into USD"))
      .toBe("لا يوجد سعر صرف مخزَّن للريال، فلا يمكن تحويل السعر إلى دولار.");
    expect(arabicReason("the local currency has 2 decimal places")).toBe("الريال يُكتب بخانتين عشريتين على الأكثر.");
    expect(arabicReason("the local currency has 3 decimal places")).toBe("الريال يُكتب بـ3 خانات عشرية على الأكثر.");
    expect(arabicReason("the local currency has 0 decimal places")).toBe("الريال يُكتب دون خانات عشرية.");
    expect(arabicReason("no rate is stored for the local currency, so an amount in it can't be turned into USD"))
      .toBe("لا يوجد سعر صرف مخزَّن للريال، فلا يمكن تحويل المبلغ إلى دولار.");
  });

  it("knows the rate refusals", () => {
    expect(arabicReason("a rate already starts on that day")).toBe("يوجد سعر صرف يبدأ في هذا اليوم.");
    expect(arabicReason("the rate can't apply from a future day")).toBe("لا يسري سعر الصرف من يوم لم يأتِ بعد.");
    expect(arabicReason("a stored amount was turned into USD with it")).toBe("حُوِّل بهذا السعر مبلغ مخزَّن، فلا يُحذف.");
    expect(arabicReason("value is unchanged")).toBe("لم تتغير القيمة.");
  });
});
