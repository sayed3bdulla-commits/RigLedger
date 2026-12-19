"""CSV / XLSX / PDF exports of the daily report.

CSV carries exact decimal strings; a cell that would start like a spreadsheet formula (a partner's
code or name) gets a leading apostrophe. XLSX stores numbers (Excel uses binary floating point;
the exact values are in CSV). PDF needs a TTF font with Arabic glyphs; text is shaped with
HarfBuzz (fpdf2 + uharfbuzz) so Arabic partner names and headers render correctly, and fonts for
other scripts (Chinese, Japanese, Korean, Thai, Devanagari) are added as fallbacks when the system
has them, so such a name still prints. Amounts are shown to the cent, half-up (`money.cents`).
"""

from __future__ import annotations

import csv
import io
import os
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.core.money import cents

COLUMNS = (
    "day", "rental_revenue_actual", "rental_hours", "mining_revenue_actual",
    "mining_revenue_unconfirmed", "mining_payouts_received", "revenue_estimate",
    "energy_kwh_measured", "energy_kwh_estimated", "electricity_cost", "fees", "other_expenses",
    "coin_change", "net_profit_actual",
)
HEADERS = {
    "en": {
        "day": "Date",
        "rental_revenue_actual": "Rental revenue (Clore + Salad, coins at today's worth)",
        "rental_hours": "Rental hours",
        "mining_revenue_actual": "Mining revenue (recognised, coins at today's worth)",
        "mining_revenue_unconfirmed": "Mining not yet confirmed (in net)",
        "mining_payouts_received": "Mining payouts (shown separately)",
        "revenue_estimate": "Estimates (not realised)", "energy_kwh_measured": "kWh measured",
        "energy_kwh_estimated": "kWh estimated", "electricity_cost": "Electricity cost",
        "fees": "Fees", "other_expenses": "Other expenses",
        "coin_change": "Coin price change (in the revenue)", "net_profit_actual": "Net profit",
        "total": "Total", "not_computed": "not computed", "title": "Daily profit report",
    },
    "ar": {
        "day": "التاريخ",
        "rental_revenue_actual": "إيرادات التأجير (Clore + Salad، بقيمة العملة اليوم)",
        "rental_hours": "ساعات التأجير",
        "mining_revenue_actual": "إيرادات التعدين المعتمدة (بقيمة العملة اليوم)",
        "mining_revenue_unconfirmed": "تعدين لم يؤكد بعد (ضمن الصافي)",
        "mining_payouts_received": "مدفوعات التعدين (منفصلة)",
        "revenue_estimate": "تقديرات غير محققة", "energy_kwh_measured": "kWh مقاس",
        "energy_kwh_estimated": "kWh تقديري", "electricity_cost": "تكلفة الكهرباء",
        "fees": "الرسوم", "other_expenses": "مصاريف أخرى",
        "coin_change": "فرق سعر العملة (ضمن الإيرادات)", "net_profit_actual": "صافي الربح",
        "total": "الإجمالي", "not_computed": "غير محسوب", "title": "تقرير الأرباح اليومية",
    },
}
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/noto/NotoNaskhArabic-Regular.ttf",  # fonts-noto-core (Ubuntu)
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",  # fonts-dejavu-core
    "C:/Windows/Fonts/tahoma.ttf",
    "C:/Windows/Fonts/arial.ttf",
)
# Fallbacks for the scripts the Arabic font lacks, the first one present of each line, with its
# face number in a collection (.ttc). fonts-noto-cjk (Ubuntu/Debian) gives the CJK one.
SCRIPT_FALLBACKS = (
    (("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf", 0),
     ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 0), ("C:/Windows/Fonts/arial.ttf", 0)),
    (("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
     ("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc", 0),
     ("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc", 0),
     ("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", 0),
     ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
     ("C:/Windows/Fonts/msyh.ttc", 0), ("C:/Windows/Fonts/simsun.ttc", 0)),
    (("/usr/share/fonts/truetype/noto/NotoSansThai-Regular.ttf", 0),
     ("C:/Windows/Fonts/tahoma.ttf", 0)),
    (("/usr/share/fonts/truetype/noto/NotoSansDevanagari-Regular.ttf", 0),
     ("C:/Windows/Fonts/Nirmala.ttc", 0), ("C:/Windows/Fonts/mangal.ttf", 0)),
)
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


class ExportError(RuntimeError):
    pass


def plain(value: Any) -> Any:
    """Decimals in fixed-point notation ("0E-8" -> "0.00000000"), recursively."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value


def safe_cell(text: str) -> str:
    """A CSV cell a spreadsheet won't run: text starting like a formula gets an apostrophe in
    front. A plain number (a negative amount) is left as it is."""
    if not text.startswith(FORMULA_START):
        return text
    try:
        Decimal(text)
    except ArithmeticError:
        return "'" + text
    return text


def _headers(report: dict[str, Any], lang: str) -> list[str]:
    h = HEADERS["ar" if lang == "ar" else "en"]
    return [h[c] for c in COLUMNS] + [f"{p['code']} {p['name']}" for p in report["partners"]]


def _cells(report: dict[str, Any], row: dict[str, Any], lang: str) -> list[Any]:
    out: list[Any] = [row["day"].isoformat() if "day" in row else HEADERS[lang]["total"]]
    out += [row[c] for c in COLUMNS[1:]]
    out += [row["partners"].get(p["id"], Decimal(0)) for p in report["partners"]]
    return out


def to_csv(report: dict[str, Any], lang: str = "en") -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([safe_cell(c) for c in _headers(report, lang)] + ["computed"])
    for r in report["rows"]:
        w.writerow([safe_cell(str(plain(c))) for c in _cells(report, r, lang)]
                   + [str(r["computed"]).lower()])
    w.writerow([safe_cell(str(plain(c))) for c in _cells(report, report["totals"], lang)] + [""])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")  # BOM so Excel opens UTF-8 Arabic correctly


def to_xlsx(report: dict[str, Any], lang: str = "en") -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "daily"
    ws.sheet_view.rightToLeft = lang == "ar"
    ws.append(_headers(report, lang))
    for cell in ws[1]:
        cell.font = Font(bold=True)
    grey = PatternFill("solid", fgColor="EEEEEE")
    for r in report["rows"]:
        ws.append([c if isinstance(c, str) else float(c) for c in _cells(report, r, lang)])
        if not r["computed"]:
            for cell in ws[ws.max_row]:
                cell.fill = grey
    totals = _cells(report, report["totals"], lang)
    ws.append([c if isinstance(c, str) else float(c) for c in totals])
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for col in ws.iter_cols(min_row=2, min_col=2):
        for cell in col:
            cell.number_format = "#,##0.00"
    ws.freeze_panes = "B2"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def find_font() -> str:
    configured = os.environ.get("PDF_FONT_PATH")
    for path in ([configured] if configured else []) + list(FONT_CANDIDATES):
        if path and Path(path).is_file():
            return path
    raise ExportError(
        "no Arabic-capable TTF font found; install fonts-noto-core or set PDF_FONT_PATH")


def script_fallbacks() -> list[tuple[str, int]]:
    """(path, face number) of each fallback script font this system has."""
    out = []
    for choices in SCRIPT_FALLBACKS:
        found = next(((path, n) for path, n in choices if Path(path).is_file()), None)
        if found:
            out.append(found)
    return out


def add_fallbacks(pdf: Any, main: str) -> None:
    """Fonts for the characters `main` lacks (Latin, CJK, Thai, Devanagari), when present."""
    names = []
    for i, (path, face) in enumerate(script_fallbacks()):
        if path == main:
            continue
        name = f"fallback{i}"
        pdf.add_font(name, fname=path, collection_font_number=face)
        pdf.add_font(name, style="B", fname=path, collection_font_number=face)
        names.append(name)
    if names:
        pdf.set_fallback_fonts(names, exact_match=False)


def to_pdf(report: dict[str, Any], lang: str = "en") -> bytes:
    from fpdf import FPDF

    font = find_font()
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_font("main", fname=font)
    pdf.add_font("main", style="B", fname=font)  # table headings request bold
    add_fallbacks(pdf, font)
    pdf.set_text_shaping(True)  # HarfBuzz: joins Arabic letters and applies bidi
    pdf.add_page()
    pdf.set_font("main", size=12)
    h = HEADERS["ar" if lang == "ar" else "en"]
    align = "R" if lang == "ar" else "L"
    pdf.cell(0, 8, h["title"], new_x="LMARGIN", new_y="NEXT", align=align)
    # Dates on their own line: mixed into Arabic text, "2026-10-01" would be bidi-reordered.
    period = f"{report['from']}  -  {report['to']}"  # ASCII: present in every font
    pdf.cell(0, 6, period, new_x="LMARGIN", new_y="NEXT", align=align)
    pdf.set_font("main", size=6.5)

    def fmt(v: Any) -> str:
        return str(cents(v)) if isinstance(v, Decimal) else str(v)

    headers = _headers(report, lang)
    body = [[fmt(c) for c in _cells(report, r, lang)] for r in report["rows"]]
    body.append([fmt(c) for c in _cells(report, report["totals"], lang)])
    if lang == "ar":  # right-to-left column order
        headers = headers[::-1]
        body = [row[::-1] for row in body]
    with pdf.table(text_align="CENTER", line_height=4, first_row_as_headings=True) as table:
        for row in [headers, *body]:
            r = table.row()
            for cell in row:
                r.cell(cell)
    return bytes(pdf.output())
