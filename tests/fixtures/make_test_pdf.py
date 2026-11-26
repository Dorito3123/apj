"""Создаёт небольшой ТЕСТОВЫЙ PDF для проверки разбора.

Все сведения в нём вымышлены и не относятся ни к одному реальному проекту.
Что проверяем этим файлом:
  - заголовки и абзацы на кириллице;
  - таблицу с заголовками и единицами измерения;
  - разницу между физическим номером страницы (1, 2, 3)
    и меткой страницы в PDF ("5", "6", "7"), а также напечатанным
    номером листа в штампе ("Лист 5" и т.д.).

Запуск: uv run python tests/fixtures/make_test_pdf.py
"""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Table, TableStyle
from reportlab.pdfgen import canvas

FONT_DIR = Path("/System/Library/Fonts/Supplemental")  # шрифты macOS с кириллицей
pdfmetrics.registerFont(TTFont("Arial", str(FONT_DIR / "Arial.ttf")))
pdfmetrics.registerFont(TTFont("Arial-Bold", str(FONT_DIR / "Arial Bold.ttf")))

OUT = Path(__file__).parent / "test_document.pdf"
W, H = A4
TEST_MARK = "ТЕСТОВЫЙ ДОКУМЕНТ — вымышленные данные"
FIRST_SHEET = 5  # напечатанный номер первого листа отличается от физической страницы 1


def header_footer(c: canvas.Canvas, sheet: int) -> None:
    c.setFont("Arial", 8)
    c.setFillColor(colors.red)
    c.drawString(40, H - 30, TEST_MARK)
    c.setFillColor(colors.black)
    c.drawRightString(W - 40, 30, f"Лист {sheet}")


def paragraph(c: canvas.Canvas, y: float, lines: list[str]) -> float:
    c.setFont("Arial", 11)
    for line in lines:
        c.drawString(50, y, line)
        y -= 16
    return y - 10


def heading(c: canvas.Canvas, y: float, text: str, size: int = 14) -> float:
    c.setFont("Arial-Bold", size)
    c.drawString(50, y, text)
    return y - size - 12


def build() -> Path:
    c = canvas.Canvas(str(OUT), pagesize=A4)
    c.setTitle("Тестовый документ Apj")

    # --- физическая страница 1 ---
    header_footer(c, FIRST_SHEET)
    y = heading(c, H - 80, "Тестовый проект «Альфа»: описание", 18)
    y = heading(c, y, "1. Общие сведения")
    y = paragraph(c, y, [
        "Это тестовый документ для проверки подготовщика Apj.",
        "Проект «Альфа» — вымышленный объект: небольшое здание",
        "с тремя типами помещений. Все цифры придуманы для теста.",
    ])
    y = heading(c, y, "2. Цель")
    paragraph(c, y, [
        "Проверить, что разбор сохраняет заголовки, абзацы, таблицы",
        "и номера страниц, и что результат можно сверить с оригиналом.",
    ])
    c.showPage()

    # --- физическая страница 2: таблица ---
    header_footer(c, FIRST_SHEET + 1)
    y = heading(c, H - 80, "3. Экспликация помещений")
    data = [
        ["Помещение", "Количество, шт.", "Площадь, м²", "Высота, м"],
        ["Тип A", "12", "18,5", "3,0"],
        ["Тип B", "6", "27,0", "3,0"],
        ["Тип C", "2", "41,2", "3,3"],
    ]
    table = Table(data, colWidths=[130, 110, 100, 90])
    table.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Arial", 11),
        ("FONT", (0, 0), (-1, 0), "Arial-Bold", 11),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
    ]))
    tw, th = table.wrapOn(c, W, H)
    table.drawOn(c, 50, y - th)
    paragraph(c, y - th - 30, ["Примечание: площади указаны без учёта балконов."])
    c.showPage()

    # --- физическая страница 3 ---
    header_footer(c, FIRST_SHEET + 2)
    y = heading(c, H - 80, "4. Открытые вопросы")
    paragraph(c, y, [
        "Бюджет проекта в этом тестовом документе не указан.",
        "Сроки строительства в этом тестовом документе не указаны.",
    ])
    c.showPage()

    # Метки страниц внутри PDF: физические страницы 1–3 подписаны как 5–7.
    c.addPageLabel(0, style="D", start=FIRST_SHEET)
    c.save()
    return OUT


if __name__ == "__main__":
    print(f"Создан: {build()}")
