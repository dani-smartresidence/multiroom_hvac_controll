"""The monthly bill as a PDF (A4), built from billing.build_report(). Fonts: DejaVu Sans, for ș and ț."""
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

FONTS = Path(__file__).parent / "fonts"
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
    text = f"{value:,.{decimals}f}"
    return text.replace(",", " ").replace(".", ",")


def build_pdf(report: dict, generated: datetime) -> bytes:
    _register_fonts()
    base = ParagraphStyle("base", fontName="DejaVu", fontSize=9, leading=12)
    small = ParagraphStyle("small", parent=base, fontSize=7.5, leading=10, textColor=colors.HexColor("#555555"))
    title = ParagraphStyle("title", parent=base, fontName="DejaVu-Bold", fontSize=15, leading=19)
    head = ParagraphStyle("head", parent=base, fontName="DejaVu-Bold", fontSize=9)

    story = [
        Paragraph(f"Facturare încălzire — {report['month']}", title),
        Paragraph(f"Generat la {generated.strftime('%d.%m.%Y %H:%M')}", small),
        Spacer(1, 6 * mm),
    ]

    rows = [[
        Paragraph("Unitate", head), Paragraph("Căldură (kWh)", head), Paragraph("Pondere", head),
        Paragraph("Gaz (kWh)", head), Paragraph("Cost lunar (RON)", head), Paragraph("Acum (RON/h)", head),
    ]]
    for u in report["units"]:
        rows.append([
            Paragraph(u["name"], base),
            _num(u["heat_kwh"], 1),
            f"{u['share'] * 100:.1f} %",
            _num(u["gas_kwh"], 1),
            _num(u["cost"]),
            _num(u["live_rate"], 2),
        ])
    rows.append([
        Paragraph("Total", head),
        _num(sum(u["heat_kwh"] for u in report["units"]), 1),
        "100 %" if report["units"] else "",
        _num(report["gas_kwh"], 1),
        _num(report["gas_cost"]),
        _num(report["live_rate"], 2),
    ])

    table = Table(rows, colWidths=[52 * mm, 26 * mm, 20 * mm, 24 * mm, 30 * mm, 26 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "DejaVu"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e9edf2")),
        ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#8a97a8")),
        ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.HexColor("#8a97a8")),
        ("FONTNAME", (0, -1), (-1, -1), "DejaVu-Bold"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story += [table, Spacer(1, 6 * mm)]

    price_note = (
        f"Preț gaz: {_num(report['price'], 3)} RON/kWh."
        if report["price_known"] else "Prețul gazului nu este disponibil; costurile sunt 0."
    )
    shares_note = (
        "Partea fiecărei unități = căldura contorizată în luna respectivă."
        if report["shares_from"] == "lunar"
        else "Nu există căldură contorizată în luna respectivă; partea = totalul contoarelor de căldură."
    )
    notes = [
        f"Gaz centrală (Apartamente Ariston): {_num(report['gas_kwh'], 1)} kWh — sursa: {report['gas_source']}.",
        price_note,
        shares_note,
        "Coloana „Acum” este o estimare din puterea termică curentă a fiecărei unități, "
        f"cu randament {int(report['efficiency'] * 100)} %.",
        "Estimare orientativă, nu document fiscal.",
    ]
    for note in notes:
        story.append(Paragraph(note, small))
        story.append(Spacer(1, 1.5 * mm))

    buf = BytesIO()
    doc = SimpleDocTemplate(
        buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Facturare încălzire {report['month']}", author="Room Climate Portal",
    )
    doc.build(story)
    return buf.getvalue()
