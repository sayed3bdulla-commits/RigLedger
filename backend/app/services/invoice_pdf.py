"""A partner invoice as an A4 PDF to send to a partner (fpdf2, Arabic shaped by HarfBuzz).

Right-to-left in Arabic: labels on the right, figures on the left. The charts are drawn as donuts
(`solid_arc` slices with a hole), so the file needs nothing but a TTF with Arabic glyphs (see
`exports.find_font`); a bold face and fallbacks for Latin, Chinese/Japanese/Korean, Thai and
Devanagari (`exports.add_fallbacks`) are used when the system has them, so any partner's name
prints. The unit is "kWh" in English and "KWH" in Arabic (the panel's choice). The notes speak of
cards on the GPU side and of machines on the ASIC side.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.money import RoundingPolicy, quantize
from app.services.exports import add_fallbacks, find_font

BRAND = (98, 80, 214)
BRAND_SOFT = (239, 236, 253)
INK = (28, 31, 43)
MUTED = (108, 114, 130)
LINE = (226, 229, 236)
PANEL = (247, 248, 251)
GOOD = (21, 150, 104)
GOOD_SOFT = (225, 246, 237)
WARN = (190, 120, 0)
WARN_SOFT = (253, 243, 222)
BAD = (214, 64, 63)
WHITE = (255, 255, 255)
SERIES = ((42, 120, 214), (235, 104, 52), (27, 175, 122), (237, 161, 0), (232, 123, 164),
          (98, 80, 214), (0, 131, 0), (227, 73, 72))
TRACK = (232, 234, 240)

PAGE_W, MARGIN = 210.0, 12.0
INNER = PAGE_W - 2 * MARGIN
BOTTOM = 287.0

BOLD_SIBLINGS = (("-Regular", "-Bold"), ("tahoma", "tahomabd"), ("arial", "arialbd"),
                 ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"))

T = {
    "ar": {
        "title": "فاتورة أرباح الشريك", "cur": "{cur}", "month": "شهر {m}",
        "number": "رقم الفاتورة",
        "draft_no": "مسودة", "issued": "تاريخ الإصدار", "period": "الفترة",
        "period_v": "من {a} إلى {b}", "partner": "الشريك", "deleted": " (محذوف)",
        "paid": "تم دفع المبلغ", "paid_on": "بتاريخ {d}", "open": "لم يُدفع بعد",
        "running": "مسودة: الشهر لم ينتهِ", "loss": "شهر خسارة", "voided": "فاتورة ملغاة",
        "k_net": "صافي الربح", "k_days": "أيام العمل", "k_days_sub": "من {n} يوم",
        "k_occ": "معدل الإشغال", "k_power": "الكهرباء",
        "statement": "كشف الحساب", "rental": "الدخل من التأجير", "mining": "الدخل من التعدين",
        "revenue": "إجمالي الدخل", "fees": "رسوم المنصة والسحب", "electricity": "الكهرباء",
        "expenses": "مصاريف أخرى", "net": "صافي الربح", "price_diff": "فرق سعر العملات",
        "late": "تعديل متأخر ({m})", "loss_line": "خصم خسارة ({m})", "moved": "نُقلت الخسارة ({m})",
        "total": "الإجمالي بعد التعديلات", "paid_amount": "المدفوع ({d})",
        "bill": "فرق فاتورة الكهرباء الحقيقية",
        "moved_off": "يُخصم من مستحق {m}", "moved_on": "يُضاف إلى مستحق {m}",
        "early": "سحب قبل تاريخ الاستحقاق ({d})",
        "part": "دفعة من المستحق ({d})", "rest_paid": "دفع الباقي ({d})",
        "reason": "السبب: {r}", "other_paid": "مدفوع من دفعات سابقة",
        "open_left": "المتبقي للدفع في {d}", "bill_fact": "الفاتورة الحقيقية {a} → {b}",
        "bill_share": "حصتك من الفرق",
        "work": "التشغيل: التأجير والتعدين", "w_rental": "تأجير", "w_mining": "تعدين",
        "w_idle": "متوقف", "days_v": "{d} يوم", "active": "أيام فيها عمل", "active_v": "{n} من {t}",
        "power": "الكهرباء", "your_kwh": "استهلاكك", "others_kwh": "باقي الشركاء",
        "tariff": "سعرك الحالي لكل KWH", "tariff_v": "{v} {cur} لكل KWH", "minor": "({f} {sub})",
        "cost": "تكلفة الكهرباء", "effective": "متوسط ما دفعته لكل KWH", "rate": "سعر الصرف",
        "rate_v": "1 {cur} = {v} دولار",
        "capital": "رأس المال", "put_in": "رأس المال المدفوع", "recovered": "المسترد",
        "remaining": "المتبقي من رأس المال", "recovered_pct": "نسبة الاسترداد",
        "days_left": "حتى الاسترداد الكامل", "days_left_v": "نحو {n} يوم",
        "done": "اكتمل الاسترداد", "unknown": "غير معروف بعد", "avg": "متوسط حصتك اليومية",
        "by_project": "تفاصيل كل مشروع", "c_project": "المشروع", "c_share": "النسبة",
        "c_kwh": "KWH", "c_tariff": "التعرفة ({cur})", "c_rental": "دخل التأجير",
        "c_mining": "دخل التعدين", "c_power": "الكهرباء ({cur})", "c_days": "أيام العمل",
        "c_net": "صافي الربح",
        "exp_title": "المصاريف المسجلة في الفترة",
        "e_note": "حصتك منها ضمن «مصاريف أخرى» في كشف الحساب.",
        "notes": "ملاحظات",
        "remark": "ملاحظة ومرفقات", "pictures": "{n} صورة مرفقة",
        "n1": "أيام العمل: الأيام التي كان فيها الكرت مؤجَّرًا أو يعدّن فعلًا حسب قراءات المنصة؛ "
              "يتوقف العدّاد عند توقف الكرت ويستأنف عند عودته.",
        "n2": "الكهرباء تُقسم بالتساوي على شركاء كل كرت، بسعر الكيلوواط المعتمد لكل شريك.",
        "n3": "المبالغ بالدولار الأمريكي، والكهرباء ب{cur_name} بسعر الصرف المذكور.",
        "n3_usd": "المبالغ بالدولار الأمريكي.",
        "n1_asic": "أيام العمل: الأيام التي كان فيها الجهاز يعدّن فعلًا حسب قراءات المنصة؛ "
                   "يتوقف العدّاد عند توقف الجهاز ويستأنف عند عودته.",
        "n2_asic": "الكهرباء تُقسم بالتساوي على شركاء كل جهاز، بسعر الكيلوواط المعتمد لكل شريك.",
        "kwh": "KWH", "no_readings": "لا قراءات", "no_readings_sub": "دخل بلا قراءات تشغيل",
        "src_own": "سعرك للمشروع", "src_all": "سعرك لكل المشاريع", "src_tariff": "تعرفة اللوحة",
        "generated": "أُنشئت من لوحة التشغيل",
    },
    "en": {
        "title": "Partner profit invoice", "cur": "{cur}", "month": "{m}", "number": "Invoice no.",
        "draft_no": "Draft", "issued": "Issued", "period": "Period", "period_v": "{a} to {b}",
        "partner": "Partner", "deleted": " (deleted)",
        "paid": "PAID", "paid_on": "on {d}", "open": "Not paid yet",
        "running": "Draft: month not over", "loss": "Loss month", "voided": "Voided invoice",
        "k_net": "Net profit", "k_days": "Days worked", "k_days_sub": "of {n} days",
        "k_occ": "Occupancy", "k_power": "Electricity",
        "statement": "Statement", "rental": "Rental income", "mining": "Mining income",
        "revenue": "Total income", "fees": "Platform and withdrawal fees",
        "electricity": "Electricity",
        "expenses": "Other expenses", "net": "Net profit", "price_diff": "Coin price difference",
        "late": "Late adjustment ({m})", "loss_line": "Loss deducted ({m})",
        "moved": "Loss carried ({m})", "total": "Total after adjustments",
        "paid_amount": "Paid ({d})",
        "bill": "Real electricity bill difference",
        "moved_off": "Taken off {m}'s due", "moved_on": "Added to {m}'s due",
        "early": "Withdrawn before the due date ({d})",
        "part": "Part of the due ({d})", "rest_paid": "Rest paid ({d})",
        "reason": "Reason: {r}", "other_paid": "Paid by earlier payments",
        "open_left": "Left to pay on {d}", "bill_fact": "Real bill {a} → {b}",
        "bill_share": "Your part of the difference",
        "work": "Operation: rental and mining", "w_rental": "Rental", "w_mining": "Mining",
        "w_idle": "Stopped", "days_v": "{d} days", "active": "Days with work",
        "active_v": "{n} of {t}",
        "power": "Electricity", "your_kwh": "Yours", "others_kwh": "Other partners",
        "tariff": "Your price per kWh now", "tariff_v": "{v} {cur} per kWh", "minor": "({f} {sub})",
        "cost": "Electricity cost", "effective": "Average paid per kWh", "rate": "Exchange rate",
        "rate_v": "1 {cur} = {v} USD",
        "capital": "Capital", "put_in": "Capital put in", "recovered": "Recovered",
        "remaining": "Capital left", "recovered_pct": "Recovered", "days_left": "Until recovered",
        "days_left_v": "about {n} days", "done": "Fully recovered", "unknown": "not known yet",
        "avg": "Your average day",
        "by_project": "Per project", "c_project": "Project", "c_share": "Share",
        "c_kwh": "kWh", "c_tariff": "Tariff ({cur})", "c_rental": "Rental income",
        "c_mining": "Mining income", "c_power": "Power ({cur})", "c_days": "Days worked",
        "c_net": "Net profit",
        "exp_title": "Expenses entered in the period",
        "e_note": "Your part is in «Other expenses» in the statement.",
        "notes": "Notes",
        "remark": "Note and attachments", "pictures": "{n} attached pictures",
        "n1": "Days worked: the days the card was really rented or mining, from the platform's "
              "readings; the counter pauses while the card is stopped.",
        "n2": "Electricity is split equally between each card's partners, at each partner's "
              "price per kWh.",
        "n3": "Amounts in US dollars; electricity in {cur_name} at the stated rate.",
        "n3_usd": "Amounts in US dollars.",
        "n1_asic": "Days worked: the days the machine was really mining, from the pool's "
                   "readings; the counter pauses while the machine is stopped.",
        "n2_asic": "Electricity is split equally between each machine's partners, at each "
                   "partner's price per kWh.",
        "kwh": "kWh", "no_readings": "No readings", "no_readings_sub": "income with no readings",
        "src_own": "your project price", "src_all": "your price", "src_tariff": "panel tariff",
        "generated": "Generated by the operations panel",
    },
}


def currency_of(inv: dict[str, Any] | None = None,
                fallback: dict[str, Any] | None = None) -> dict[str, Any]:
    """The local currency an invoice is in: the one it was made in (`local_currency`, kept with
    it), else `fallback` (the panel's now), else Bahraini dinars."""
    from app.services.local_currency import BAHRAINI_DINAR, Currency

    given = (inv or {}).get("local_currency") or fallback
    try:
        cur = Currency(**{k: given[k] for k in Currency.__dataclass_fields__}) if given \
            else BAHRAINI_DINAR
    except (KeyError, TypeError):
        cur = BAHRAINI_DINAR
    return {**cur.fields(), "is_usd": cur.is_usd, "subunit_factor": cur.subunit_factor}


def _texts(lang: str, currency: dict[str, Any] | None = None) -> dict[str, str]:
    """T[lang] with the local currency's names (Bahraini dinars by default): its Arabic sign in
    Arabic, its code in English."""
    cur = currency or currency_of()
    ar = lang == "ar"
    sign = (cur.get("symbol_ar") or cur["code"]) if ar else cur["code"]
    sub = (cur.get("subunit_ar") if ar else cur.get("subunit_en")) or ""
    fill = {"{cur}": sign, "{cur_name}": cur["name_ar"] if ar else cur["name_en"],
            "{sub}": sub}
    out = {}
    for key, text in T[lang].items():
        for mark, value in fill.items():
            text = text.replace(mark, value)
        out[key] = text
    if not sub or not cur.get("subunit_factor"):
        out["minor"] = ""
    if cur.get("is_usd"):
        out["n3"] = out["n3_usd"]
    return out


def _named(project: dict[str, Any], t: dict[str, str]) -> str:
    """A deleted project is still named on an invoice while money is owed on it, marked."""
    return project["name"] + (t["deleted"] if project.get("deleted") else "")


def _d(v: Any) -> Decimal:
    return Decimal(str(v)) if v is not None else Decimal(0)


def _round(v: Any, digits: int) -> Decimal:
    """Half-up, as every page shows it (`money.cents` for two places)."""
    return quantize(_d(v), Decimal(1).scaleb(-digits), RoundingPolicy.HALF_UP)


def usd(v: Any, digits: int = 2) -> str:
    x = _round(v, digits)
    text = f"{abs(x):,.{digits}f}"
    return f"-${text}" if x < 0 else f"${text}"


def num(v: Any, digits: int = 2) -> str:
    return f"{_round(v, digits):,.{digits}f}"


def rate_text(v: Any) -> str:
    """A price per kWh: up to 6 places, trailing zeros dropped but at least 3."""
    text = f"{_round(v, 6):f}".rstrip("0")
    whole, _, frac = text.partition(".")
    return f"{whole}.{frac.ljust(3, '0')}"


def _bold_of(font: str) -> str | None:
    for a, b in BOLD_SIBLINGS:
        if a in font:
            path = font.replace(a, b)
            if Path(path).is_file():
                return path
    return None


class _Doc:
    def __init__(self, lang: str, currency: dict[str, Any] | None = None) -> None:
        from fpdf import FPDF

        self.lang = lang
        self.rtl = lang == "ar"
        self.t = _texts("ar" if self.rtl else "en", currency)
        pdf = FPDF(orientation="P", unit="mm", format="A4")
        font = find_font()
        pdf.add_font("main", fname=font)
        pdf.add_font("main", style="B", fname=_bold_of(font) or font)
        add_fallbacks(pdf, font)
        pdf.set_text_shaping(True)
        pdf.set_auto_page_break(False)
        pdf.set_margins(MARGIN, MARGIN, MARGIN)
        pdf.add_page()
        self.pdf = pdf
        self.y = MARGIN

    # -- primitives ----------------------------------------------------------------------------
    def font(self, size: float, bold: bool = False, color: tuple[int, int, int] = INK) -> None:
        self.pdf.set_font("main", "B" if bold else "", size)
        self.pdf.set_text_color(*color)

    def text(self, x: float, y: float, w: float, h: float, s: str, align: str = "S") -> None:
        """align "S": start of the reading direction (right in Arabic); "E": its end; "C"."""
        a = {"S": "R" if self.rtl else "L", "E": "L" if self.rtl else "R", "C": "C"}[align]
        self.pdf.set_xy(x, y)
        self.pdf.cell(w, h, s, align=a)

    def box(self, x: float, y: float, w: float, h: float, fill: tuple[int, int, int],
            border: tuple[int, int, int] | None = None, r: float = 2.5) -> None:
        self.pdf.set_fill_color(*fill)
        if border:
            self.pdf.set_draw_color(*border)
            self.pdf.set_line_width(0.25)
        self.pdf.rect(x, y, w, h, style="DF" if border else "F", round_corners=True,
                      corner_radius=r)

    def col(self, x: float, w: float) -> float:
        """A column given from the reading start: mirrored in Arabic."""
        return PAGE_W - MARGIN - x - w if self.rtl else MARGIN + x

    def need(self, h: float) -> None:
        if self.y + h > BOTTOM:
            self.pdf.add_page()
            self.y = MARGIN

    def heading(self, x: float, y: float, w: float, s: str) -> None:
        self.pdf.set_fill_color(*BRAND)
        bar = x + w - 1.2 if self.rtl else x
        self.pdf.rect(bar, y + 1.2, 1.2, 4.6, style="F")
        self.font(10.5, True)
        self.text(x + (0 if self.rtl else 3), y, w - 3, 7, s)

    def donut(self, cx: float, cy: float, r: float, hole: float,
              slices: list[tuple[float, tuple[int, int, int]]], centre: str, sub: str) -> None:
        pdf = self.pdf
        total = sum(v for v, _ in slices if v > 0)
        if total <= 0:
            pdf.set_fill_color(*TRACK)
            pdf.circle(cx, cy, r, style="F")
        else:
            start = 270.0  # the top: y grows downwards, so angles grow clockwise
            shown = [(v, c) for v, c in slices if v > 0]
            for v, c in shown:
                sweep = 360.0 * v / total
                pdf.set_fill_color(*c)
                if len(shown) == 1:
                    pdf.circle(cx, cy, r, style="F")
                else:
                    pdf.solid_arc(cx - r, cy - r, 2 * r, start, start + sweep, style="F")
                start += sweep
        pdf.set_fill_color(*WHITE)
        pdf.circle(cx, cy, hole, style="F")
        self.font(10, True)
        self.text(cx - hole, cy - 4.6, 2 * hole, 5, centre, "C")
        self.font(6.5, False, MUTED)
        self.text(cx - hole, cy + 0.6, 2 * hole, 4, sub, "C")

    def legend(self, x: float, y: float, w: float,
               rows: list[tuple[tuple[int, int, int], str, str, str, str]]) -> float:
        """Rows of (colour, label, value, sub, sub figure) from `y`; returns the y below them."""
        for color, label, value, sub, figure in rows:
            sw = x + w - 3 if self.rtl else x
            self.pdf.set_fill_color(*color)
            self.pdf.rect(sw, y + 1.6, 3, 3, style="F", round_corners=True, corner_radius=0.8)
            self.font(8.5)
            self.text(x + (0 if self.rtl else 5), y, w - 5, 6, label)
            self.font(8.5, True)
            self.text(x, y, w - 5, 6, value, "E")
            y += 5.2
            if sub or figure:
                self.font(6.8, False, MUTED)
                self.text(x + (0 if self.rtl else 5), y - 0.8, w - 5, 4, sub)
                self.text(x, y - 0.8, w - 5, 4, figure, "E")
                y += 3.6
        return y

    def facts(self, x: float, y: float, w: float, rows: list[tuple[str, str]],
              bold_last: bool = False) -> float:
        for i, (label, value) in enumerate(rows):
            self.font(8.2, False, MUTED)
            self.text(x, y, w, 5.2, label)
            self.font(8.6, bold_last and i == len(rows) - 1)
            self.text(x, y, w, 5.2, value, "E")
            self.pdf.set_draw_color(*LINE)
            self.pdf.set_line_width(0.15)
            self.pdf.line(x, y + 5.4, x + w, y + 5.4)
            y += 5.8
        return y


def _status(doc: _Doc, inv: dict[str, Any]) -> tuple[str, tuple[int, int, int],
                                                       tuple[int, int, int], str]:
    t = doc.t
    if inv.get("voided"):
        return t["voided"], BAD, (252, 232, 232), ""
    status = inv["status"]
    if status == "paid":
        return t["paid"], GOOD, GOOD_SOFT, t["paid_on"].format(d=inv["paid"]["on"] or "")
    if status == "running":
        return t["running"], WARN, WARN_SOFT, ""
    if status == "loss":
        return t["loss"], BAD, (252, 232, 232), ""
    return t["open"], WARN, WARN_SOFT, ""


def render(inv: dict[str, Any], lang: str = "ar", remark: dict[str, Any] | None = None,
           currency: dict[str, Any] | None = None) -> bytes:
    """`inv` is an invoice as `invoice.build` makes it (or as it was saved); `remark` the owner's
    note and pictures on it (`invoice_notes.for_pdf`); `currency` the panel's local currency, for
    an invoice saved before it kept its own (`currency_of`)."""
    money_in = currency_of(inv, currency)
    doc = _Doc(lang, money_in)
    pdf, t = doc.pdf, doc.t
    money, power, work, rec = inv["money"], inv["electricity"], inv["work"], inv["recovery"]
    cur = t["cur"]
    places = int(money_in["decimals"])
    dollars_only = bool(money_in["is_usd"])  # the local currency is the dollar: no second figure
    factor = money_in["subunit_factor"]
    month_label = inv["month_name"][doc.lang]

    def loc(v: Any) -> str:
        return f"{num(v, places)} {cur}"

    def has_loc(v: Any) -> bool:
        return v is not None and not dollars_only

    def in_loc(v: Any) -> str:
        """The same amount in the local currency, after a label (inside it, so the bidi order
        holds); nothing when the local currency is the dollar."""
        return f"  ({loc(v)})" if has_loc(v) else ""

    def pct(v: Any) -> str:
        return f"{num(v, 1)}%" if v is not None else "—"

    def days(v: Any) -> str:
        return t["days_v"].format(d=num(v, 1))

    # -- header band ---------------------------------------------------------------------------
    pdf.set_fill_color(*BRAND)
    pdf.rect(0, 0, PAGE_W, 31, style="F")
    half = INNER / 2
    doc.font(18, True, WHITE)
    doc.text(doc.col(0, half), 6.5, half, 10, t["title"])
    doc.font(12, False, (226, 222, 255))
    doc.text(doc.col(0, half), 16.5, half, 7, t["month"].format(m=month_label))
    meta = [(t["number"], inv.get("number") or t["draft_no"]), (t["issued"], inv["issued_on"]),
            (t["period"], f"{inv['from']}  →  {inv['to']}")]
    y, mx, mw = 6.0, doc.col(half + 10, half - 10), half - 10
    for label, value in meta:
        doc.font(7.5, False, (214, 209, 252))
        doc.text(mx, y, mw, 6, label)
        doc.font(8.5, True, WHITE)
        doc.text(mx, y, mw, 6, str(value), "E")
        y += 6.6
    doc.y = 36

    # -- partner and status ----------------------------------------------------------------------
    label, ink, soft, sub = _status(doc, inv)
    doc.box(MARGIN, doc.y, INNER, 17, PANEL, LINE)
    doc.font(7.2, False, MUTED)
    doc.text(doc.col(4, 120), doc.y + 1.8, 120, 5, t["partner"])
    doc.font(12.5, True)
    doc.text(doc.col(4, 120), doc.y + 5.8, 120, 7, inv["partner"]["name"])
    projects = "  ·  ".join(f"{_named(p, t)} ({num(p['percent'], 1)}%)" for p in inv["projects"])
    doc.font(7.2, False, MUTED)
    doc.text(doc.col(4, 126), doc.y + 11.6, 126, 5, projects)
    stamp = doc.col(INNER - 52, 48)
    doc.box(stamp, doc.y + 2.5, 48, 12, soft, ink, r=3)
    doc.font(10.5, True, ink)
    doc.text(stamp, doc.y + (3.2 if sub else 5.2), 48, 6.5, label, "C")
    if ink == GOOD:  # a drawn tick: the Arabic fonts have no check mark glyph
        cx, cy = (stamp + 48 - 6.5 if doc.rtl else stamp + 6.5), doc.y + 8.5
        pdf.set_fill_color(*GOOD)
        pdf.circle(cx, cy, 3, style="F")
        pdf.set_draw_color(*WHITE)
        pdf.set_line_width(0.6)
        pdf.line(cx - 1.4, cy + 0.1, cx - 0.4, cy + 1.2)
        pdf.line(cx - 0.4, cy + 1.2, cx + 1.5, cy - 1.0)
    if sub:
        doc.font(7, False, ink)
        doc.text(stamp, doc.y + 9, 48, 4.5, sub, "C")
    doc.y += 21

    # -- key figures: each one appears here and nowhere else as a headline --------------------
    gap = 4.0
    kw = (INNER - 3 * gap) / 4
    # Income with no work seen at all (history typed in, a pool with no readings): the machines
    # weren't stopped, the panel just has no readings for them.
    no_readings = _d(work["worked_days"]) == 0 and _d(money["revenue_usd"]) > 0
    occ = (_d(work["rental_pct"]) + _d(work["mining_pct"])
           if work["rental_pct"] is not None and not no_readings else None)
    kwh = t["kwh"]
    kpis = [
        (t["k_net"], usd(money["net_usd"]),
         loc(money["net_local"]) if has_loc(money.get("net_local")) else "", True),
        (t["k_days"], "—" if no_readings else num(work["worked_days"], 1),
         t["no_readings_sub"] if no_readings else
         t["k_days_sub"].format(n=num(work["elapsed_days"], 1).rstrip("0").rstrip(".")), False),
        (t["k_occ"], pct(occ), "", False),
        (t["k_power"], loc(power["cost_local"]) if has_loc(power["cost_local"]) else usd(
            money["electricity_usd"]), f"{num(power['kwh'], 1)} {kwh}", False),
    ]
    for i, (k, v, s, hero) in enumerate(kpis):
        x = doc.col(i * (kw + gap), kw)
        doc.box(x, doc.y, kw, 19, BRAND if hero else WHITE, None if hero else LINE)
        doc.font(7.2, False, (226, 222, 255) if hero else MUTED)
        doc.text(x + 3, doc.y + 2, kw - 6, 5, k)
        doc.font(13.5, True, WHITE if hero else (BAD if v.startswith("-") else INK))
        doc.text(x + 3, doc.y + 7, kw - 6, 7.5, v)
        if s:
            doc.font(6.8, False, (226, 222, 255) if hero else MUTED)
            doc.text(x + 3, doc.y + 13.6, kw - 6, 4.5, s)
    doc.y += 24

    # -- statement (start column) and work donut (end column) ------------------------------------
    cw = (INNER - 8) / 2
    top = doc.y
    sx, wx = doc.col(0, cw), doc.col(cw + 8, cw)
    doc.heading(sx, top, cw, t["statement"])
    bill = _d(money.get("bill_usd") or 0)
    power_local = money.get("panel_electricity_local") if bill else money["electricity_local"]
    rows: list[tuple[str, str, tuple[int, int, int] | None, bool]] = [
        (t["rental"], usd(money["rental_usd"]), None, False),
        (t["mining"], usd(money["mining_usd"]), None, False),
        (t["revenue"], usd(money["revenue_usd"]), None, True),
        (t["fees"] + (in_loc(money["fixed_fee_local"]) if money.get("fixed_fee_local") else ""),
         usd(-_d(money["fees_usd"])), MUTED, False),
        (t["electricity"] + in_loc(power_local),
         usd(-_d(money["electricity_usd"])), MUTED, False),
    ]
    if bill:  # a credit (the bill came in under the panel's figure) adds to their profit
        rows.append((t["bill"], usd(-bill), GOOD if bill < 0 else MUTED, False))
    rows += [
        (t["expenses"], usd(-_d(money["expenses_usd"])), MUTED, False),
        (t["net"] + in_loc(money.get("net_local")), usd(money["net_usd"]), None, True),
    ]
    for a in money["adjustments"]:
        key = {"price_diff": "price_diff", "late": "late", "loss": "loss_line",
               "moved": "moved"}[a["type"]]
        rows.append((t[key].format(m=a["month"]), usd(a["amount_usd"]), None, False))
    if money["adjustments"]:
        rows.append((t["total"] + in_loc(money.get("total_local")), usd(money["total_usd"]), None,
                     True))
    payments = inv.get("payments") or []
    for p in payments:
        if p["closes"]:
            continue
        rows.append((t["early" if p["early"] else "part"].format(d=p["on"]),
                     usd(p["amount_usd"]), GOOD, False))
        if p.get("notes"):
            rows.append((t["reason"].format(r=p["notes"][:70]), "", MUTED, False))
    if _d(inv.get("other_paid_usd") or 0):
        rows.append((t["other_paid"], usd(inv["other_paid_usd"]), GOOD, False))
    if inv.get("paid"):
        close = next((p for p in payments if p["closes"]), None)
        if close and any(not p["closes"] for p in payments):
            rows.append((t["rest_paid"].format(d=close["on"]), usd(close["amount_usd"]), GOOD,
                         False))
        else:
            rows.append((t["paid_amount"].format(d=inv["paid"]["on"] or month_label)
                         + in_loc(inv["paid"].get("local")),
                         usd(inv["paid"]["usd"]), GOOD, False))
        moved = inv.get("moved")
        if moved:  # changed after it was paid: settled on a later month
            rows.append((t["moved_off" if _d(moved["usd"]) < 0 else "moved_on"].format(
                m=moved["month_name"][doc.lang]), usd(moved["usd"]), MUTED, False))
    elif inv.get("open_usd") is not None:
        rows.append((t["open_left"].format(d=inv.get("due_on") or "")
                     + in_loc(inv.get("open_local")), usd(inv["open_usd"]), None, True))
    y = top + 8.5
    step = 5.8 if len(rows) <= 10 else 5.0  # a long statement still fits the page
    for label_, value, color, strong in rows:
        if not value:  # a note under the line before it
            doc.font(7, False, MUTED)
            doc.text(sx + 5, y - 0.8, cw - 7, 4.2, label_)
            y += 3.8
            continue
        if strong:
            doc.box(sx, y - 0.3, cw, step, BRAND_SOFT, r=1.2)
        doc.font(8.3, strong, INK)
        doc.text(sx + 2, y - (5.8 - step) / 2, cw - 4, 5.2, label_)
        doc.font(8.5, strong, BAD if value.startswith("-") and color is None else (color or INK))
        doc.text(sx + 2, y - (5.8 - step) / 2, cw - 4, 5.2, value, "E")
        y += step
    left_end = y

    doc.heading(wx, top, cw, t["work"])
    r = 15.5
    lw = cw - 2 * r - 8

    def ring_x(x: float) -> float:
        return x + (cw - r - 2 if doc.rtl else r + 2)

    def legend_x(x: float) -> float:
        return x + (0 if doc.rtl else 2 * r + 8)

    cy = top + 9 + r
    rental_d, mining_d, idle_d = (_d(work["rental_days"]), _d(work["mining_days"]),
                                  _d(work["idle_days"]))
    doc.donut(ring_x(wx), cy, r, r * 0.62,
              [(float(rental_d), SERIES[0]), (float(mining_d), SERIES[2]), (float(idle_d), TRACK)],
              pct(occ), t["k_occ"])
    ly = doc.legend(legend_x(wx), top + 9, lw, [
        (SERIES[0], t["w_rental"], days(rental_d), pct(work["rental_pct"]),
         usd(money["rental_usd"])),
        (SERIES[2], t["w_mining"], days(mining_d), pct(work["mining_pct"]),
         usd(money["mining_usd"])),
        (TRACK, t["no_readings"], days(idle_d), "—", "") if no_readings else
        (TRACK, t["w_idle"], days(idle_d), pct(work["idle_pct"]), ""),
    ])
    ly = max(ly, cy + r + 2.5)
    ly = doc.facts(wx, ly, cw, [
        (t["active"], t["active_v"].format(n=work["active_days"], t=inv["days"])),
    ])
    doc.y = max(left_end, ly) + 4

    # -- electricity (start) and capital (end) ---------------------------------------------------
    doc.need(62)
    top = doc.y
    cy = top + 9 + r
    doc.heading(sx, top, cw, t["power"])
    mine_kwh = _d(power["kwh"])
    others = max(_d(power["project_kwh"]) - mine_kwh, Decimal(0))
    doc.donut(ring_x(sx), cy, r, r * 0.62, [(float(mine_kwh), SERIES[5]), (float(others), TRACK)],
              num(mine_kwh, 1), kwh)
    doc.legend(legend_x(sx), top + 9, lw, [
        (SERIES[5], t["your_kwh"], f"{num(mine_kwh, 1)} {kwh}", "", ""),
        (TRACK, t["others_kwh"], f"{num(others, 1)} {kwh}", "", ""),
    ])
    tariff = power["tariff_local_per_kwh"]
    sources = {p["price"]["source"] for p in inv["projects"]}
    own = [p["price"] for p in inv["projects"] if p["price"]["source"] != "tariff"]
    if own and own[0]["local_per_kwh"] is not None:
        tariff = own[0]["local_per_kwh"]
    tariff_line = (t["tariff_v"].format(v=rate_text(tariff)) + ("  " + t["minor"].format(
        f=num(_d(tariff) * factor, 1)) if t["minor"] else "")) if tariff is not None else "—"
    src = " / ".join(t[f"src_{s}"] for s in sorted(sources)) if sources else ""
    fy = doc.facts(sx, cy + r + 2.5, cw, [
        (t["tariff"] + (f" ({src})" if src else ""), tariff_line),
        (t["effective"], t["tariff_v"].format(v=rate_text(power["effective_local_per_kwh"]))
         if power["effective_local_per_kwh"] is not None else "—"),
        # No exchange rate when the local currency is the dollar.
        *([] if dollars_only else [(t["rate"], t["rate_v"].format(
            v=rate_text(power["local_usd"])) if power["local_usd"] else "—")]),
        # The local currency alone: a dollar figure inside the Arabic line would be reordered by
        # the bidi rules; the statement has it in dollars.
        # each real bill: its amount (the panel's figure is the bill less the whole gap), then
        # their part of the difference
        *[fact for b in inv.get("bills") or [] for fact in (
            (t["bill_fact"].format(a=b["from"], b=b["to"]), usd(b["bill_usd"])),
            (t["bill_share"], usd(-_d(b["gap_usd"]))))],
        (t["cost"], loc(power["cost_local"]) if has_loc(power["cost_local"])
         else usd(power["cost_usd"])),
    ], bold_last=True)

    doc.heading(wx, top, cw, t["capital"])
    capital, recovered = _d(rec["capital"]), max(_d(rec["recovered"]), Decimal(0))
    remaining = _d(rec["remaining"])
    doc.donut(ring_x(wx), cy, r, r * 0.62,
              [(float(min(recovered, capital)), GOOD), (float(remaining), TRACK)],
              pct(rec["recovered_pct"]), t["recovered_pct"])
    doc.legend(legend_x(wx), top + 9, lw, [
        (GOOD, t["recovered"], usd(recovered), "", ""),
        (TRACK, t["remaining"], usd(remaining), "", ""),
    ])
    left = rec["days_left"]
    gy = doc.facts(wx, cy + r + 2.5, cw, [
        (t["put_in"], usd(capital)),
        (t["avg"], usd(rec["avg_daily"])),
        (t["days_left"], t["done"] if left == 0 else t["days_left_v"].format(n=left)
         if left is not None else t["unknown"]),
    ], bold_last=True)
    doc.y = max(fy, gy) + 4

    # -- per project: what each of their projects earned and burned (the owner, 2026-12-13: for
    # everyone, one project or more) ------------------------------------------------------------
    if inv["projects"]:
        doc.need(15 + 6.4 * len(inv["projects"]))
        doc.heading(MARGIN, doc.y, INNER, t["by_project"])
        doc.y += 8.5
        cols = [(t["c_project"], 38), (t["c_share"], 14), (t["c_kwh"], 18), (t["c_tariff"], 20),
                (t["c_power"], 22), (t["c_rental"], 20), (t["c_mining"], 20), (t["c_days"], 14),
                (t["c_net"], 20)]

        def row_cells(values: list[str], y: float, head: bool) -> None:
            if head:
                doc.box(MARGIN, y - 0.3, INNER, 6, PANEL, r=1)
            x = 0.0
            for (_, w), v in zip(cols, values, strict=True):
                doc.font(7.4, head, MUTED if head else INK)
                doc.text(doc.col(x, w), y, w, 5.4, v, "S" if x == 0 else "C")
                x += w

        row_cells([c for c, _ in cols], doc.y, True)
        doc.y += 6.4
        for p in inv["projects"]:
            price = p["price"]["local_per_kwh"]
            power = p.get("electricity_local")
            row_cells([_named(p, t), pct(p["percent"]), num(p["kwh"], 1),
                       rate_text(price) if price is not None else "—",
                       num(power, places) if power is not None else "—",
                       usd(p.get("rental_usd", 0)), usd(p.get("mining_usd", 0)),
                       num(p["worked_days"], 1), usd(p["net"])],
                      doc.y, False)
            pdf.set_draw_color(*LINE)
            pdf.set_line_width(0.15)
            pdf.line(MARGIN, doc.y + 5.8, MARGIN + INNER, doc.y + 5.8)
            doc.y += 6.2
        doc.y += 3

    # -- expenses --------------------------------------------------------------------------------
    if inv["expenses"]:
        shown = inv["expenses"][:12]
        doc.need(16 + 5.8 * len(shown))
        doc.heading(MARGIN, doc.y, INNER, t["exp_title"])
        doc.y += 8.5
        for x in shown:
            doc.font(7.8)
            doc.text(doc.col(0, 24), doc.y, 24, 5.4, str(x["day"]))
            doc.text(doc.col(26, INNER - 60), doc.y, INNER - 60, 5.4, x["description"][:80])
            doc.font(7.8, True)
            doc.text(doc.col(INNER - 32, 32), doc.y, 32, 5.4, usd(x["amount_usd"]), "E")
            doc.y += 5.8
        doc.font(6.8, False, MUTED)
        doc.text(MARGIN, doc.y, INNER, 5, t["e_note"])
        doc.y += 5

    if remark:
        _remark(doc, remark)

    # -- notes and footer ------------------------------------------------------------------------
    # The notes squeeze into what is left of the page before they take a page of their own.
    tight = BOTTOM - doc.y >= 14 and BOTTOM - doc.y < 20
    line_h = 3.3 if tight else 4.2
    doc.need(20 if not tight else 14)
    doc.box(MARGIN, doc.y, INNER, 5.4 + 3 * line_h + 1, PANEL, LINE)
    doc.font(7.2 if tight else 7.6, True, INK)
    doc.text(MARGIN + 3, doc.y + (0.6 if tight else 1.2), INNER - 6, 5, t["notes"])
    doc.font(6 if tight else 6.5, False, MUTED)
    side = "_asic" if inv.get("kind") == "asic" else ""
    for i, key in enumerate((f"n1{side}", f"n2{side}", "n3")):
        doc.text(MARGIN + 3, doc.y + 5.2 + i * line_h, INNER - 6, line_h, "• " + t[key])
    pages = pdf.pages_count
    number = inv.get("number") or t["draft_no"]
    for page in range(1, pages + 1):
        pdf.page = page
        doc.font(6.5, False, MUTED)
        doc.text(MARGIN, 290.5, INNER, 4, f"{t['generated']} · {number} · {page}/{pages}", "C")
    return bytes(pdf.output())


def _remark(doc: _Doc, remark: dict[str, Any]) -> None:
    """The owner's note in its words, then its pictures three to a row, each fitted in its cell."""
    from io import BytesIO

    pdf, t = doc.pdf, doc.t
    text = (remark.get("text") or "").strip()
    pictures: list[tuple[bytes, int, int]] = remark.get("images") or []
    lines: list[str] = []
    if text:
        doc.font(8.2)
        pdf.set_xy(MARGIN + 4, 0)
        lines = pdf.multi_cell(INNER - 8, 4.6, text, dry_run=True, output="LINES",
                               align="R" if doc.rtl else "L")
    box_h = 9 + 4.6 * len(lines) + (2 if lines else 0)
    doc.need(box_h + (52 if pictures else 0))
    doc.heading(MARGIN, doc.y, INNER, t["remark"])
    if pictures:
        doc.font(7, False, MUTED)
        doc.text(MARGIN, doc.y + 0.6, INNER, 6, t["pictures"].format(n=len(pictures)), "E")
    doc.y += 8.5
    if lines:
        h = 4.6 * len(lines) + 5
        doc.box(MARGIN, doc.y, INNER, h, BRAND_SOFT, None, 2)
        doc.font(8.2)
        pdf.set_xy(MARGIN + 4, doc.y + 2.5)
        pdf.multi_cell(INNER - 8, 4.6, text, align="R" if doc.rtl else "L")
        doc.y += h + 3
    gap, per_row, cell_h = 4.0, 3, 46.0
    cell_w = (INNER - gap * (per_row - 1)) / per_row
    for start in range(0, len(pictures), per_row):
        doc.need(cell_h + 3)
        for i, (data, w, h) in enumerate(pictures[start:start + per_row]):
            x = doc.col(i * (cell_w + gap), cell_w)
            doc.box(x, doc.y, cell_w, cell_h, PANEL, LINE, 2)
            scale = min((cell_w - 3) / w, (cell_h - 3) / h)
            iw, ih = w * scale, h * scale
            pdf.image(BytesIO(data), x=x + (cell_w - iw) / 2, y=doc.y + (cell_h - ih) / 2,
                      w=iw, h=ih)
        doc.y += cell_h + gap
    doc.y += 1
