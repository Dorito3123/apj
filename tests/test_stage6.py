"""Проверки этапа 6: сканы (OCR страниц PDF), длинные таблицы, пределы. Запуск: uv run pytest

Тестовые PDF создаёт tests/fixtures/make_hard_pdfs.py; все сведения в них вымышлены.
"""

import json
import sys
from pathlib import Path

import pytest

import apj.ocr
import apj.processing
from apj.pipeline import add_document
from apj.search import search, tokenize
from apj.storage import Project

FIXTURES = Path(__file__).parent / "fixtures"
SCAN = FIXTURES / "test_scan.pdf"
LONG_TABLE = FIXTURES / "test_long_table.pdf"
TEXT_PDF = FIXTURES / "test_document.pdf"
needs_macos = pytest.mark.skipif(sys.platform != "darwin", reason="Apple Vision есть только в macOS")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    return Project.create("demo", "Демо")


def pages_of(project: Project, ver: dict) -> list[dict]:
    path = project.root / ver["processing"]["outputs"]["pages"]
    return json.loads(path.read_text(encoding="utf-8"))["pages"]


@needs_macos
def test_scan_is_recognized_and_searchable(project):
    result = add_document(project, SCAN, "Скан (тест)")
    p = result.version["processing"]
    assert p["state"] == "done"
    assert p["ocr"]["state"] == "done" and p["ocr"]["pages"] == 2 and not p["ocr"]["docling_ocr"]
    assert any("Похоже на скан" in w for w in p["warnings"])
    assert any("Текст распознан OCR" in w and "1–2" in w for w in p["warnings"])

    pages = pages_of(project, result.version)
    assert [pg["text_source"] for pg in pages] == ["ocr", "ocr"]
    assert pages[0]["text_chars"] == 0 and pages[0]["ocr_chars"] > 0  # текстового слоя нет
    page_md = (project.root / pages[0]["markdown"]).read_text(encoding="utf-8")
    assert "Распознанный текст (OCR" in page_md and "паркет" in page_md

    hit = search(project, "дубовый паркет").hits[0]
    assert (hit.section["section_id"], hit.section["page_no"]) == ("doc-001-v1-p0001", 1)
    section = (project.root / hit.section["path"]).read_text(encoding="utf-8")
    assert "РАСПОЗНАН OCR" in section
    assert search(project, "33,3 м²").hits  # OCR читает «м²» как «м2» — поиск их не различает


def test_ocr_disabled_keeps_pdf(project, monkeypatch):
    monkeypatch.setattr(apj.ocr, "OCR_ENABLED", False)
    p = add_document(project, SCAN).version["processing"]
    assert p["state"] == "done" and p["ocr"]["state"] == "skipped"
    assert any("только на изображении: 1–2" in w for w in p["warnings"])
    assert any("не выполнено" in w and "APJ_OCR=0" in w for w in p["warnings"])


def test_text_pdf_needs_no_ocr(project):
    p = add_document(project, TEXT_PDF).version["processing"]
    assert p["ocr"]["state"] == "skipped" and p["ocr"]["reason"] == "у всех страниц есть текстовый слой"
    assert p["outputs"]["ocr"] is None


def test_long_table_split_by_pages_keeps_header(project):
    result = add_document(project, LONG_TABLE, "Экспликация (тест)")
    assert result.version["processing"]["tables"] == 2  # одна таблица на каждой странице
    hit = search(project, "декоративная штукатурка").hits[0]
    assert hit.section["page_no"] == 2
    assert "Площадь, м²" in hit.snippet and "Номер 45" in hit.snippet  # шапка повторена в PDF


def test_too_many_pages_rejected_before_copy(project, monkeypatch):
    monkeypatch.setattr(apj.processing, "MAX_PAGES", 1)
    result = add_document(project, LONG_TABLE)
    assert result.outcome == "rejected" and "страниц, предел — 1" in result.message
    assert not any((project.root / "originals").iterdir())


@needs_macos
def test_readding_with_docling_ocr_reprocesses(project):
    first = add_document(project, SCAN)
    assert not first.version["processing"]["ocr"]["docling_ocr"]
    again = add_document(project, SCAN, ocr=True)  # тот же файл, но попросили OCR внутри Docling
    assert again.outcome == "processed"
    p = again.version["processing"]
    assert p["ocr"]["docling_ocr"] is True
    assert {pg["text_source"] for pg in pages_of(project, again.version)} == {"docling_ocr"}
    assert len(project.load_manifest()["documents"][0]["versions"]) == 1  # без второй копии


def test_superscripts_normalized():
    assert tokenize("м²") == tokenize("м2")


def test_tiles_merge_duplicates_and_keep_fuller_text(monkeypatch):
    """Надпись в зоне перекрытия двух фрагментов попадает в результат один раз — полным вариантом."""
    fake = {
        # левый фрагмент видит начало надписи до своего края (x 0,50–0,54 страницы)
        "left": [{"text": "1 3", "confidence": 1.0, "bbox_frac": [0.926, 0.5, 1.0, 0.52]}],
        "right": [
            {"text": "1 350", "confidence": 1.0, "bbox_frac": [0.074, 0.5, 0.15, 0.52]},
            {"text": "Ванна", "confidence": 1.0, "bbox_frac": [0.5, 0.2, 0.6, 0.22]},
        ],
    }
    monkeypatch.setattr(apj.ocr, "recognize_lines", lambda image: fake[image])
    lines = apj.ocr.recognize_regions([("left", (0.0, 0.0, 0.54, 1.0)), ("right", (0.46, 0.0, 1.0, 1.0))])
    assert [line["text"] for line in lines] == ["Ванна", "1 350"]  # сверху вниз, дубль убран


@needs_macos
def test_large_sheet_ocr_reads_small_text(project, tmp_path):
    """Мелкие подписи на крупном листе без текстового слоя читаются по фрагментам."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    # лист 55×30 см как картинка (текста-слоя нет), мелкие подписи по всему полю
    sheet = Image.new("RGB", (4600, 2480), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.truetype("/System/Library/Fonts/SFNS.ttf", 26)
    labels = {(300, 400): "Котельная 4,2", (2200, 1200): "Кладовая 6,8", (4000, 2100): "Тамбур 3,1"}
    for xy, text in labels.items():
        draw.text(xy, text, fill="black", font=font)
    pdf = tmp_path / "sheet.pdf"
    c = canvas.Canvas(str(pdf), pagesize=(1559, 842))
    c.drawImage(ImageReader(sheet), 0, 0, 1559, 842)
    c.save()

    p = add_document(project, pdf, "Лист (тест)").version["processing"]
    ocr = json.loads((project.root / p["outputs"]["ocr"]).read_text(encoding="utf-8"))
    texts = [line["text"] for line in ocr["pages_lines"]["1"]]
    for label in labels.values():
        assert texts.count(label) == 1, texts  # каждая подпись найдена ровно один раз
