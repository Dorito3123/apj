"""Создаёт ТЕСТОВЫЕ «сложные» PDF для этапа 6. Все сведения вымышлены.

  test_scan.pdf       — «скан»: страницы — картинки с текстом, текстового слоя нет (нужен OCR);
  test_long_table.pdf — таблица, которая переходит на вторую страницу (шапка повторена).

Запуск: uv run python tests/fixtures/make_hard_pdfs.py
"""

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

HERE = Path(__file__).parent
FONT = "/System/Library/Fonts/Supplemental/Arial.ttf"  # шрифт macOS с кириллицей
W, H = A4

SCAN_PAGES = [
    [
        "ТЕСТОВЫЙ ДОКУМЕНТ (скан)",
        "Ведомость отделки, лист 1",
        "Номер типа D: площадь 33,3 м², потолок 2,9 м",
        "Пол: дубовый паркет, цвет натуральный",
    ],
    [
        "ТЕСТОВЫЙ ДОКУМЕНТ (скан)",
        "Ведомость отделки, лист 2",
        "Санузел типа D: керамогранит 60x120, серый",
        "Освещение: светильники 2700 К",
    ],
]


def make_scan() -> Path:
    out = HERE / "test_scan.pdf"
    c = canvas.Canvas(str(out), pagesize=A4)
    font = ImageFont.truetype(FONT, 44)
    for lines in SCAN_PAGES:
        # страница как фото листа: 150 dpi, слегка серый фон
        img = Image.new("RGB", (1240, 1754), (245, 245, 240))
        draw = ImageDraw.Draw(img)
        for i, line in enumerate(lines):
            draw.text((100, 150 + i * 110), line, fill=(20, 20, 20), font=font)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        buf.seek(0)
        c.drawImage(ImageReader(buf), 0, 0, W, H)
        c.showPage()
    c.save()
    return out


def make_long_table() -> Path:
    out = HERE / "test_long_table.pdf"
    pdfmetrics.registerFont(TTFont("Arial", FONT))
    rows = [["Помещение", "Этаж", "Площадь, м²", "Отделка стен"]]
    rows += [[f"Номер {i:02d}", str(1 + i // 20), f"{18 + i % 7},{i % 10}", "краска"] for i in range(1, 61)]
    rows[45][3] = "декоративная штукатурка"  # тестовая «иголка» на второй странице
    table = Table(rows, repeatRows=1)  # шапка повторяется на каждой странице
    table.setStyle(
        TableStyle([("FONT", (0, 0), (-1, -1), "Arial", 10), ("GRID", (0, 0), (-1, -1), 0.5, "black")])
    )
    doc = SimpleDocTemplate(str(out), pagesize=A4, title="ТЕСТОВЫЙ ДОКУМЕНТ — экспликация")
    doc.build([table])
    return out


if __name__ == "__main__":
    print(make_scan(), make_long_table())
