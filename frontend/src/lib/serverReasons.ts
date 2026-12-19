import { currencyCode, currencyWords, localCurrency } from "./panel";

// The server explains a refusal in English. These are the ones a form on this panel can run into.
const REASONS: Record<string, string> = {
  "nothing is owed to this partner": "لا يوجد مستحق لهذا الشريك.",
  "that is more than is owed": "المبلغ أكبر من المستحق.",
  "a running month can't be paid until it has ended": "الشهر الجاري لا يُدفع حتى ينتهي.",
  "that month is part of the first due month": "هذا الشهر ضمن أول شهر استحقاق.",
  "nothing is owed to this partner on this side": "لا يوجد مستحق لهذا الشريك في هذا القسم.",
  "that month is already paid": "هذا الشهر مدفوع من قبل.",
  "that month is a loss: nothing to pay": "هذا الشهر خسارة: لا شيء يُدفع.",
  "nothing is open on that month": "لا شيء غير مدفوع في هذا الشهر.",
  "no electricity is due": "لا يوجد مبلغ كهرباء متبقٍ.",
  "password must not contain the username": "يجب ألا تحتوي كلمة السر على اسم المستخدم.",
  "a description is required": "اكتب وصفًا.",
  "a device with this name already exists": "يوجد جهاز بهذا الاسم.",
  "a card with this serial number already exists": "يوجد كرت بهذا الرقم التسلسلي.",
  "a rate version already starts on that date": "يوجد تسعير يبدأ في هذا التاريخ.",
  "a reason is required": "اكتب السبب.",
  "a rental price needs its currency and period (hour or day)": "سعر التأجير يحتاج عملة ومدة (ساعة أو يوم).",
  "a tariff already starts on that date": "يوجد سعر كهرباء يبدأ في هذا التاريخ في هذا القسم.",
  "a version already starts on that date; choose another date": "توجد نسب تبدأ في هذا التاريخ. اختر تاريخًا آخر.",
  "a date in the future": "التاريخ في المستقبل.",
  "the period ends before it starts": "تنتهي الفترة قبل أن تبدأ.",
  "the period ends after today": "تنتهي الفترة بعد اليوم.",
  "the bill is more than zero": "مبلغ الفاتورة يجب أن يكون أكبر من صفر.",
  "tick at least one partner": "حدد شريكًا واحدًا على الأقل.",
  "a ticked partner has no part in this project": "أحد الشركاء المحددين لا حصة له في هذا المشروع.",
  "this project has no partners yet": "لا شركاء في هذا المشروع بعد.",
  "another bill of this project covers part of that period": "توجد فاتورة أخرى لهذا المشروع تغطي جزءًا من هذه الفترة.",
  // The server says "the local currency" whatever the install's currency is; the Arabic names it.
  "no rate is stored for the local currency, so a bill in it can't be turned into USD": "لا يوجد سعر صرف مخزَّن لل{{lc_word_ar}}، فلا يمكن تحويل الفاتورة إلى دولار.",
  "no rate is stored for the local currency, so a price in it can't be turned into USD": "لا يوجد سعر صرف مخزَّن لل{{lc_word_ar}}، فلا يمكن تحويل السعر إلى دولار.",
  "the currency is USD or the local currency": "العملة دولار أو {{lc_word_ar}}.",
  "no rate is stored for the local currency, so an amount in it can't be turned into USD": "لا يوجد سعر صرف مخزَّن لل{{lc_word_ar}}، فلا يمكن تحويل المبلغ إلى دولار.",
  "a rate already starts on that day": "يوجد سعر صرف يبدأ في هذا اليوم.",
  "the rate can't apply from a future day": "لا يسري سعر الصرف من يوم لم يأتِ بعد.",
  "a stored amount was turned into USD with it": "حُوِّل بهذا السعر مبلغ مخزَّن، فلا يُحذف.",
  "already voided": "أُلغيت هذه العملية من قبل.",
  "amount must be positive (negative only for adjustments)": "يجب أن يكون المبلغ أكبر من صفر.",
  "amount must not be zero": "يجب ألا يكون المبلغ صفرًا.",
  "archived devices are read-only; restore it first": "الجهاز مؤرشف. استعده أولًا.",
  "cannot remove or deactivate the last active admin": "لا يمكن إيقاف آخر مدير نشط.",
  "card already removed": "أُزيل هذا الكرت من قبل.",
  "choose the device this expense belongs to": "اختر الجهاز الذي يخصه المصروف.",
  "choose the shared-capital asset that pays this expense": "اختر رأس المال الذي يدفع هذا المصروف.",
  "custom allocation needs non-negative device weights": "أدخل أوزانًا موجبة للأجهزة.",
  "each partner needs a name and an amount of 0 or more": "كل شريك يحتاج اسمًا ومبلغًا.",
  "each percentage must be between 0 and 100": "يجب أن تكون كل نسبة بين 0 و100.",
  "end before start": "النهاية قبل البداية.",
  "end date before start date": "تاريخ النهاية قبل تاريخ البداية.",
  "enter how much at least one partner paid": "أدخل مبلغ شريك واحد على الأقل.",
  "give the project a name": "اكتب اسم المشروع.",
  "the machine needs a name": "اكتب اسم الجهاز.",
  "move its devices to another project first": "انقل أجهزته إلى مشروع آخر أولًا.",
  "the electricity percents must add up to 100": "يجب أن يكون مجموع نسب الكهرباء 100%.",
  "give every partner a percent of the electricity": "اكتب نسبة الكهرباء لكل شريك.",
  "each electricity percent is between 0 and 100": "يجب أن تكون كل نسبة كهرباء بين 0 و100.",
  "negative amounts are only allowed as corrections": "لا يقبل المبلغ السالب إلا في التصحيح.",
  "partner code already exists": "رمز الشريك مستخدم.",
  "percentages allow at most 6 decimal places": "النسبة تقبل 6 خانات عشرية على الأكثر.",
  "percentages must add up to exactly 100": "يجب أن يكون مجموع النسب 100 بالضبط.",
  "range too long": "الفترة طويلة جدًا.",
  "removal date is before installation date": "تاريخ الإزالة قبل تاريخ التركيب.",
  "target hashrate must be positive": "يجب أن يكون الهاش المستهدف أكبر من صفر.",
  "the owner's account can't be demoted or deactivated": "لا يمكن إيقاف حساب المالك أو تغيير دوره.",
  "this card has a split set by hand on the partners page": "لهذا الكرت نسب مضبوطة يدويًا في صفحة الشركاء.",
  "this coin and address already exist": "هذه العملة وهذا العنوان مضافان من قبل.",
  "this device/card already has an asset": "لهذا الجهاز أو الكرت أصل من قبل.",
  "this rental already exists": "هذا التأجير مسجل من قبل.",
  "username already exists": "اسم المستخدم مستخدم.",
  "value is unchanged": "لم تتغير القيمة.",
  "nothing has left the Clore wallet since the last entry": "لم يخرج شيء من محفظة Clore منذ آخر تسجيل. تُقرأ المحفظة مع كل مزامنة.",
  "the wallet was read again meanwhile; check the amounts and try again": "قُرئت المحفظة من جديد وتغيّرت الكمية. راجعها ثم أعد المحاولة.",
  "enter how much it brought": "اكتب كم طلع لك من البيع.",
  "what left the wallet is worth nothing at today's price": "ما خرج من المحفظة لا قيمة له بسعر اليوم.",
  "only the last entry can be undone": "يمكن التراجع عن آخر تسجيل فقط.",
};

/** The reason in Arabic when it's known; otherwise as the server wrote it, rather than nothing. */
export function arabicReason(reason: string): string {
  const atLeast = /^password must be at least (\d+) characters$/.exec(reason);
  if (atLeast) return `يجب ألا تقل كلمة السر عن ${atLeast[1]} حرفًا.`;
  const elsewhere = /^(.+) belongs to the other section of the panel$/.exec(reason);
  if (elsewhere) return `${elsewhere[1]} يتبع القسم الآخر من اللوحة.`;
  const byHand = /^(.+) has a split set by hand on the partners page$/.exec(reason);
  if (byHand) return `${byHand[1]} له نسب مضبوطة يدويًا في صفحة الشركاء.`;
  const noPrice = /^no (?:price|exchange rate) for (\S+)/.exec(reason);
  if (noPrice) return `لا يوجد سعر مسجّل لعملة ${currencyCode(noPrice[1])}.`;
  const owed = /^this project still has money owed: partners (-?[\d.]+), electricity (-?[\d.]+)$/.exec(reason);
  if (owed) {
    const parts = [Number(owed[1]) !== 0 && `أرصدة الشركاء فيه $${owed[1]}`, Number(owed[2]) !== 0 && `الكهرباء $${owed[2]}`].filter(Boolean);
    return `لا يُؤرشف المشروع قبل تسوية حساباته. ما زال غير مسوّى: ${parts.join("، و")}.`;
  }
  // The local currency's name, as the strings files take it.
  const words = currencyWords(localCurrency());
  const places = /^the local currency has (\d+) decimal places$/.exec(reason);
  if (places) {
    const n = Number(places[1]);
    const most = n === 0 ? "دون خانات عشرية" : n === 1 ? "بخانة عشرية واحدة على الأكثر"
      : n === 2 ? "بخانتين عشريتين على الأكثر" : `بـ${n} خانات عشرية على الأكثر`;
    return `ال${words.lc_word_ar} يُكتب ${most}.`;
  }
  const known = REASONS[reason];
  if (!known) return reason;
  return known.replace(/\{\{(\w+)\}\}/g, (all, key: string) => words[key] ?? all);
}
