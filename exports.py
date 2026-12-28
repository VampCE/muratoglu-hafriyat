import os
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import CondPageBreak, Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

HERE = os.path.dirname(os.path.abspath(__file__))
LOGO = os.path.join(HERE, "static", "logo.png")
pdfmetrics.registerFont(TTFont("TR", os.path.join(HERE, "fonts", "DejaVuSans.ttf")))

# sütun: (başlık, PDF genişlik payı, sayı mı)
COLUMNS = {
    "work_date": ("Tarih", 11, False), "company": ("Şirket", 16, False), "subcontractor": ("Taşeron", 13, False),
    "machine": ("Makine", 14, False), "employee": ("Çalışan", 13, False), "job": ("İş Türü", 18, False),
    "quantity": ("Miktar", 8, True), "unit": ("Birim", 9, False), "unit_price": ("Birim Fiyat", 14, True),
    "total": ("Tutar", 15, True), "dump_site": ("Döküm Yeri", 12, False), "note": ("Açıklama", 26, False),
}


def tr_num(v, digits=2):
    s = f"{float(v or 0):,.{digits}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def tl(v):
    return tr_num(v) + " ₺"


def qty(v):
    if v is None:
        return ""
    s = tr_num(v)
    return s.rstrip("0").rstrip(",")


def summary(rows, avans=0.0, kdv=None):
    ara = round(sum(float(r["total"] or 0) for r in rows), 2)
    net = round(ara - avans, 2)
    out = [("Ara toplam", ara)]
    if avans:
        out.append(("Avans", -avans))
    if kdv:
        k = round(max(net, 0) * kdv / 100, 2)
        out.append((f"KDV (%{kdv:g})", k))
        net = round(net + k, 2)
    out.append(("Genel toplam", net))
    return out


def _cell(r, c):
    v = r.get(c)
    if v is None:
        return ""
    if c == "work_date":
        return v.strftime("%d.%m.%Y")
    if c == "quantity":
        return qty(v)
    if c in ("unit_price", "total"):
        return tl(v) if float(v) else ""
    return str(v)


def _as_text(ws):
    """Kullanıcı metni "=" ile başlasa bile formül olarak çalışmasın."""
    for row in ws.iter_rows():
        for c in row:
            if c.data_type == "f":
                c.data_type = "s"


def xlsx(rows, cols, title, avans=0.0, kdv=None):
    wb = Workbook()
    ws = wb.active
    ws.title = "Hakediş"
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([])
    ws.append([COLUMNS[c][0] for c in cols])
    for c in ws[3]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="26323A")
    for r in rows:
        ws.append([float(r[c]) if COLUMNS[c][2] and r[c] is not None else r[c] for c in cols])
    last = 3 + len(rows)
    for i, c in enumerate(cols, 1):
        ws.column_dimensions[get_column_letter(i)].width = max(11, COLUMNS[c][1] * 1.25)
        fmt = {"work_date": "DD.MM.YYYY", "quantity": "#,##0.##", "unit_price": "#,##0.00", "total": "#,##0.00"}.get(c)
        for row in range(4, last + 1):
            cell = ws.cell(row, i)
            if fmt:
                cell.number_format = fmt
            if c in ("note", "job"):
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    if "total" in cols:
        n = last + 2
        col = cols.index("total") + 1
        for name, v in summary(rows, avans, kdv):
            if col > 1:
                ws.cell(n, col - 1, name).font = Font(bold=True)
            x = ws.cell(n, col, v)
            x.font, x.number_format = Font(bold=True), "#,##0.00"
            n += 1
    ws.freeze_panes = "A4"
    _as_text(ws)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


_WHOLE = ("work_date", "quantity", "unit", "unit_price", "total")  # bu sütunlar satır atlamaz


def _fit(rows, cols, W):
    """Tarih ve sayılar bölünmeyecek, kalan sütunlar sayfaya sığacak yazı boyu ve genişlikleri bulur."""
    flex = [c for c in cols if c not in _WHOLE]
    share = sum(COLUMNS[c][1] for c in flex) or 1
    for fs in (8, 7.5, 7, 6.5, 6, 5.5):
        need = {c: max(stringWidth(t, "TR", fs) for t in [COLUMNS[c][0]] + [_cell(r, c) for r in rows]) + 9.5
                for c in cols if c in _WHOLE}
        left = W - sum(need.values())
        if left >= sum(COLUMNS[c][1] for c in flex) * 4 * fs / 8:
            break
    if not flex:
        k = W / sum(need.values())
        return fs, [need[c] * k for c in cols]
    return fs, [need[c] if c in need else left * COLUMNS[c][1] / share for c in cols]


def pdf(rows, cols, title, subtitle, split=None, avans=0.0, kdv=None, yon=None):
    share = sum(COLUMNS[c][1] for c in cols)
    size = landscape(A4) if yon == "yatay" or (yon != "dikey" and share > 115) else A4
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=size, leftMargin=30, rightMargin=30, topMargin=32, bottomMargin=36, title=title)
    W = size[0] - 60
    fs, widths = _fit(rows, cols, W)
    base = ParagraphStyle("b", fontName="TR", fontSize=fs, leading=fs * 1.25, splitLongWords=1)
    right = ParagraphStyle("r", parent=base, alignment=TA_RIGHT)
    head = ParagraphStyle("h", parent=base, textColor=colors.white)
    headr = ParagraphStyle("hr", parent=head, alignment=TA_RIGHT)
    big = ParagraphStyle("t", parent=base, fontSize=15, leading=19)
    logo = ""
    if os.path.exists(LOGO):
        w, h = ImageReader(LOGO).getSize()
        k = min(120 / w, 62 / h)
        logo = Image(LOGO, width=w * k, height=h * k, hAlign="RIGHT")
    top = Table([[[Paragraph(escape(title), big), Spacer(1, 4), Paragraph(escape(subtitle), base)], logo]],
                colWidths=[W * .75, W * .25])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("RIGHTPADDING", (0, 0), (-1, -1), 0), ("LINEBELOW", (0, 0), (-1, -1), .8, colors.grey),
                             ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
    story = [top, Spacer(1, 12)]

    # Satır normalde sayfa sonunda bölünmez; yalnızca bir sayfaya sığmayacak kadar uzun metin bölünür
    huge = any(len(str(r.get(c) or "")) > 600 for r in rows for c in cols)

    def table(part):
        data = [[Paragraph(COLUMNS[c][0], headr if COLUMNS[c][2] else head) for c in cols]]
        data += [[Paragraph(escape(_cell(r, c)), right if COLUMNS[c][2] else base) for c in cols] for r in part]
        t = Table(data, colWidths=widths, repeatRows=1, splitInRow=int(huge))
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#26323a")),
                               ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#b9bfc2")),
                               ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 4),
                               ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
        return t

    if split in ("machine", "subcontractor"):
        kind = "Makine: " if split == "machine" else "Taşeron: "
        for m in sorted({r[split] or "" for r in rows}):
            part = [r for r in rows if (r[split] or "") == m]
            story.append(CondPageBreak(110))
            if m:  # taşeronsuz işler başlıksız yazılır
                story += [Paragraph(escape(kind + m), ParagraphStyle("m", parent=base, fontSize=10, leading=14)), Spacer(1, 3)]
            story.append(table(part))
            if "total" in cols:
                story.append(Paragraph(f"{escape(m or part[0]["company"])} toplamı: {tl(sum(float(r['total'] or 0) for r in part))}", right))
            story.append(Spacer(1, 12))
    else:
        story += [table(rows), Spacer(1, 12)]
    if "total" in cols:
        t = Table([[Paragraph(n, right), Paragraph(tl(v), right)] for n, v in summary(rows, avans, kdv)],
                  colWidths=[W * .75, W * .25])
        t.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), .8, colors.black)]))
        story.append(t)
    def foot(c, d):
        c.setFont("TR", 7)
        c.drawRightString(size[0] - 30, 20, f"Sayfa {d.page}")

    doc.build(story, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()
