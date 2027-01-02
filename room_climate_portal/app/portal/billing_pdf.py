"""One unit's monthly heating bill as a PDF (A4), built from billing.build_report(): a summary and the
month day by day. Fonts: DejaVu Sans, for ș and ț."""
from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .billing import unit_of

FONTS = Path(__file__).parent / "fonts"
MONTHS_RO = ("ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie",
             "octombrie", "noiembrie", "decembrie")
_REGISTERED = False


def _register_fonts() -> None:
    global _REGISTERED
    if _REGISTERED:
        return
    pdfmetrics.registerFont(TTFont("DejaVu", str(FONTS / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVu-Bold", str(FONTS / "DejaVuSans-Bold.ttf")))
    _REGISTERED = True


def _num(value: float, decimals: int = 2) -> str:
    """Romanian number format: 1 234,56."""
    return f"{value:,.{decimals}f}".replace(",", " ").replace(".", ",")


def month_label(month: str) -> str:
    year, mon = month.split("-")
    return f"{MONTHS_RO[int(mon) - 1]} {year}"


def build_unit_pdf(report: dict, unit_id: str, generated: datetime) -> bytes:
    unit = unit_of(report, unit_id)
    if unit is None:
        raise KeyError(unit_id)
    _register_fonts()
    base = ParagraphStyle("base", fontName="DejaVu", fontSize=9, leading=12)
    small = ParagraphStyle("small", parent=base, fontSize=7.5, leading=10, textColor=colors.HexColor("#555555"))
    title = ParagraphStyle("title", parent=base, fontName="DejaVu-Bold", fontSize=15, leading=19)
    head = ParagraphStyle("head", parent=base, fontName="DejaVu-Bold", fontSize=9)
    big = ParagraphStyle("big", parent=base, fontName="DejaVu-Bold", fontSize=13, leading=17)

    story = [
        Paragraph(f"Încălzire — {unit['name']}", title),
        Paragraph(f"Perioada: {month_label(report['month'])} · generat la {generated.strftime('%d.%m.%Y %H:%M')}", small),
        Spacer(1, 6 * mm),
    ]

    summary = [
        ["Căldură contorizată", f"{_num(unit['heat_kwh'], 1)} kWh"],
        ["Pondere din gazul centralei", f"{unit['share'] * 100:.1f} %".replace(".", ",")],
        ["Gaz alocat", f"{_num(unit['gas_kwh'], 1)} kWh"],
        ["Preț gaz", f"{_num(report['price'], 3)} RON/kWh" if report["price_known"] else "indisponibil"],
    ]
    table = Table(summary, colWidths=[70 * mm, 50 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "DejaVu"),
        ("FONTSIZE", (0, 0), (-1, -1), 9.5),
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, -2), 0.3, colors.HexColor("#d5dbe3")),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [table, Spacer(1, 4 * mm), Paragraph(f"Total de plată (estimat): {_num(unit['cost'])} RON", big),
              Spacer(1, 7 * mm), Paragraph("Consum pe zile", head), Spacer(1, 2 * mm)]

    rows = [[Paragraph(h, head) for h in ("Zi", "Căldură (kWh)", "Pondere", "Gaz alocat (kWh)", "Cost (RON)")]]
    for day in report["days"]:
        u = day["units"][unit_id]
        mark = " *" if day["estimated"] else ""
        rows.append([
            datetime.fromisoformat(day["day"]).strftime("%d.%m.%Y") + mark,
            _num(u["heat_kwh"], 1),
            f"{u['share'] * 100:.1f} %".replace(".", ","),
            _num(u["gas_kwh"], 1),
            _num(u["cost"]),
        ])
    rows.append([Paragraph("Total", head), _num(unit["heat_kwh"], 1), "", _num(unit["gas_kwh"], 1), _num(unit["cost"])])
    days = Table(rows, colWidths=[34 * mm, 32 * mm, 24 * mm, 36 * mm, 30 * mm], repeatRows=1, hAlign="LEFT")
    days.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "DejaVu"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9edf2")),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#8a97a8")),
        ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.HexColor("#8a97a8")),
        ("FONTNAME", (0, -1), (-1, -1), "DejaVu-Bold"),
        ("TOPPADDING", (0, 0), (-1, -1), 2.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
    ]))
    story += [days, Spacer(1, 6 * mm)]

    notes = [
        "Gazul centralei „Apartamente Ariston” din fiecare zi se împarte între apartamente și garsoniere după căldura "
        "măsurată de contorul fiecăreia în aceeași zi. Ponderea = partea unității din acel gaz.",
        f"Gaz total al centralei în lună: {_num(report['gas_kwh'], 1)} kWh (sursa: {report['gas_source']}).",
    ]
    if report["estimated_days"]:
        basis = "ponderea lunii" if report["fallback_from"] == "lunar" else "totalul contoarelor de căldură"
        notes.append(f"* Zi fără căldură contorizată: gazul ei s-a împărțit după {basis}.")
    notes.append("Estimare orientativă, nu document fiscal.")
    for note in notes:
        story += [Paragraph(note, small), Spacer(1, 1.5 * mm)]

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
        title=f"Încălzire {unit['name']} {report['month']}", author="Room Climate Portal",
    )
    doc.build(story)
    return buf.getvalue()
