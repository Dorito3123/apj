"""Проверки картинок (PNG, JPG) как документов проекта. Запуск: uv run pytest

Все картинки здесь рисуются в тесте — это тестовые данные, а не материалы реального проекта.
"""

import json
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from streamlit.testing.v1 import AppTest

import apj.processing
from apj.cli import main
from apj.pipeline import add_document
from apj.storage import Project

APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path / "projects"))
    return Project.create("demo", "Демо")


def screenshot(path: Path, size=(1200, 800)) -> Path:
    """Тестовый «скриншот»: PNG с прозрачным фоном и цветным прямоугольником."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste((230, 180, 60, 255), (100, 100, 500, 600))
    image.save(path)
    return path


def test_screenshot_as_reference(project, tmp_path):
    src = screenshot(tmp_path / "lamp.png")
    result = add_document(project, src, "Лампа", "Нравится форма и тёплый свет", "reference")
    assert result.outcome == "processed", result.message

    doc = project.load_manifest()["documents"][0]
    ver = doc["versions"][0]
    p = ver["processing"]
    assert (doc["title"], ver["status"]) == ("Лампа", "reference")
    assert (p["kind"], p["page_count"], p["width_px"], p["height_px"]) == ("image", 1, 1200, 800)
    assert p["outputs"]["docling_json"] is None  # разбора Docling у картинки нет
    # оригинал не изменён и сохранил расширение
    original = project.root / ver["original_path"]
    assert original.suffix == ".png" and original.read_bytes() == src.read_bytes()

    pages = json.loads((project.root / p["outputs"]["pages"]).read_text(encoding="utf-8"))
    assert pages["kind"] == "image" and len(pages["pages"]) == 1
    page = pages["pages"][0]
    assert page["pdf_page_label"] is None and page["printed_page_number"] is None
    assert page["tiles"] == [] and page["text_chars"] == 0
    with Image.open(project.root / page["image"]) as preview:
        assert preview.size == (1200, 800)  # меньше 1568 px — не увеличиваем и не уменьшаем
    md = (project.root / p["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert page["image"] in md and "главное содержание — на изображении" in md

    # тот же скриншот второй раз — не копируется и не разбирается
    assert add_document(project, src).outcome == "reused"


def test_phone_photo_is_rotated_and_large_image_tiled(project, tmp_path):
    photo = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # Orientation: снято «боком», показывать с поворотом на 90°
    Image.new("RGB", (4000, 3000), "gray").save(photo, exif=exif)

    result = add_document(project, photo, "Фото чертежа")
    assert result.ok, result.message
    pages_path = project.root / result.version["processing"]["outputs"]["pages"]
    page = json.loads(pages_path.read_text(encoding="utf-8"))["pages"][0]
    # после поворота картинка стоит вертикально: 3000 × 4000
    assert (page["width_px"], page["height_px"]) == (3000, 4000)
    with Image.open(project.root / page["image"]) as preview:
        assert max(preview.size) == 1568 and preview.width < preview.height
    # 3000 / 1568 -> 2 столбца, 4000 / 1568 -> 3 ряда
    assert page["tiles_grid"] == [3, 2] and len(page["tiles"]) == 6
    assert all((project.root / t["image"]).is_file() for t in page["tiles"])


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("fake.png", b"not an image at all", "не открывается как картинка"),
        ("empty.jpg", b"", "пустой"),
        ("anim.gif", b"GIF89a", "не поддерживается"),
    ],
)
def test_bad_files_are_rejected_before_copy(project, tmp_path, name, content, message):
    f = tmp_path / name
    f.write_bytes(content)
    result = add_document(project, f)
    assert result.outcome == "rejected" and message in result.message
    assert project.load_manifest()["documents"] == []
    assert not any((project.root / "originals").iterdir())


def test_other_format_inside_png_name_is_rejected(project, tmp_path):
    f = tmp_path / "really_bmp.png"
    Image.new("RGB", (10, 10)).save(f, format="BMP")
    result = add_document(project, f)
    assert result.outcome == "rejected" and "BMP" in result.message


def test_pixel_limit(project, tmp_path, monkeypatch):
    monkeypatch.setattr(apj.processing, "MAX_IMAGE_MEGAPIXELS", 0.5)
    result = add_document(project, screenshot(tmp_path / "big.png"))  # 1200×800 ≈ 1 Мп
    assert result.outcome == "rejected" and "Мп" in result.message


def test_cli_add_image(project, tmp_path, capsys):
    src = screenshot(tmp_path / "lamp.png")
    assert main(["add", "demo", str(src), "--status", "reference", "--purpose", "лампа"]) == 0
    assert main(["show", "demo"]) == 0
    assert "[reference] lamp" in capsys.readouterr().out


def test_ui_shows_image(project, tmp_path):
    add_document(project, screenshot(tmp_path / "lamp.png"), "Лампа", "Нравится форма", "reference")
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    shown = " ".join(m.value for m in at.markdown) + " ".join(c.value for c in at.caption)
    assert "Картинка 1200×800 px" in shown
    assert "Назначение: Нравится форма" in shown
    assert "Извлечённый текст страницы" not in shown


# ---------- распознавание текста (OCR, Apple Vision) ----------

needs_macos = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision есть только в macOS")
SYSTEM_FONT = "/System/Library/Fonts/SFNS.ttf"  # системный шрифт macOS, есть кириллица и ₽


def text_image(path: Path, lines: list[str]) -> Path:
    font = ImageFont.truetype(SYSTEM_FONT, 40)
    image = Image.new("RGB", (1200, 120 * len(lines) + 80), "white")
    draw = ImageDraw.Draw(image)
    for i, line in enumerate(lines):
        draw.text((50, 50 + 120 * i), line, fill="black", font=font)
    image.save(path)
    return path


@needs_macos
def test_ocr_reads_russian_and_english(project, tmp_path):
    src = text_image(
        tmp_path / "shop.png",
        ["ТЕСТОВЫЙ ДОКУМЕНТ", "Подвесной светильник, 40 Вт", "Цена: 12 900 ₽", "Brass pendant lamp"],
    )
    result = add_document(project, src, "Лампа из магазина", status="reference")
    p = result.version["processing"]
    assert p["ocr"]["state"] == "done" and p["ocr"]["lines"] == 4

    ocr = json.loads((project.root / p["outputs"]["ocr"]).read_text(encoding="utf-8"))
    texts = [line["text"] for line in ocr["lines"]]
    assert texts[0] == "ТЕСТОВЫЙ ДОКУМЕНТ"  # строки идут сверху вниз
    assert "Подвесной светильник, 40 Вт" in texts and "Brass pendant lamp" in texts
    assert "12 900 ₽" in texts[2]
    first = ocr["lines"][0]["bbox_frac"]  # координаты от левого верхнего угла
    assert first[0] < 0.1 and first[1] < 0.2 and first[2] > first[0] and first[3] > first[1]

    pages = json.loads((project.root / p["outputs"]["pages"]).read_text(encoding="utf-8"))
    page = pages["pages"][0]
    assert page["text_source"] == "ocr" and page["text_chars"] > 0
    page_md = (project.root / page["markdown"]).read_text(encoding="utf-8")
    assert "РАСПОЗНАН OCR" in page_md and "Brass pendant lamp" in page_md
    doc_md = (project.root / p["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "## Распознанный текст (OCR)" in doc_md


@needs_macos
def test_image_without_text(project, tmp_path):
    p = add_document(project, screenshot(tmp_path / "lamp.png")).version["processing"]
    assert p["state"] == "done" and p["ocr"] == {
        "engine": "apple-vision", "state": "done", "languages": ["ru-RU", "en-US"], "lines": 0
    }  # fmt: skip
    assert p["warnings"] == []
    md = (project.root / p["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "OCR текста не нашёл" in md


def test_ocr_disabled_or_failing_keeps_image(project, tmp_path, monkeypatch):
    import apj.ocr

    monkeypatch.setattr(apj.ocr, "OCR_ENABLED", False)
    p = add_document(project, screenshot(tmp_path / "a.png")).version["processing"]
    assert p["state"] == "done" and p["ocr"]["state"] == "skipped"
    assert "APJ_OCR=0" in p["warnings"][0] and p["outputs"]["ocr"] is None

    def broken(regions):
        raise RuntimeError("Vision упал")

    monkeypatch.setattr(apj.processing, "recognize_regions", broken)
    p = add_document(project, screenshot(tmp_path / "b.png", (900, 600))).version["processing"]
    assert p["state"] == "done" and p["ocr"]["state"] == "error"
    assert "Vision упал" in p["warnings"][0]
    assert (project.root / p["outputs"]["pages"]).is_file()


@needs_macos
def test_ui_shows_ocr_text(project, tmp_path):
    add_document(project, text_image(tmp_path / "t.png", ["ТЕСТОВЫЙ ДОКУМЕНТ", "Цена: 500"]))
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert "распознано строк текста: 2" in " ".join(c.value for c in at.caption)
    assert "Цена: 500" in " ".join(t.value for t in at.text)
