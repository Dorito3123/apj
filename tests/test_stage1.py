"""Проверки этапа 1. Запуск: uv run pytest"""

import json
from pathlib import Path

import pytest
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.pdfgen import canvas

from apj.cli import main
from apj.processing import FileCheckError, check_pdf

FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    return tmp_path


def test_page_labels_differ_from_physical_numbers():
    info = check_pdf(FIXTURE)
    assert info["page_count"] == 3
    assert info["page_labels"] == ["5", "6", "7"]


def test_empty_file(tmp_path):
    f = tmp_path / "empty.pdf"
    f.write_bytes(b"")
    with pytest.raises(FileCheckError, match="пустой"):
        check_pdf(f)


def test_damaged_file(tmp_path):
    f = tmp_path / "broken.pdf"
    f.write_bytes(b"%PDF-1.4\nnot a real pdf")
    with pytest.raises(FileCheckError, match="не открывается"):
        check_pdf(f)


def test_password_protected_file(tmp_path):
    f = tmp_path / "locked.pdf"
    c = canvas.Canvas(str(f), encrypt=StandardEncryption("secret", canPrint=0))
    c.drawString(100, 700, "locked")
    c.save()
    with pytest.raises(FileCheckError, match="паролем"):
        check_pdf(f)


def test_end_to_end_and_duplicate(projects, capsys):
    assert main(["init", "demo"]) == 0
    assert main(["add", "demo", str(FIXTURE)]) == 0
    root = projects / "demo"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    ver = manifest["documents"][0]["versions"][0]
    assert ver["processing"]["state"] == "done"
    # оригинал не изменён
    assert (root / ver["original_path"]).read_bytes() == FIXTURE.read_bytes()
    md = (root / ver["processing"]["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "Площадь, м²" in md and "18,5" in md
    pages = json.loads((root / ver["processing"]["outputs"]["pages"]).read_text(encoding="utf-8"))
    assert [p["pdf_page_label"] for p in pages["pages"]] == ["5", "6", "7"]
    assert pages["pages"][1]["tables"] == 1
    # изображения страниц: A4 не режется на фрагменты
    for page in pages["pages"]:
        assert (root / page["image"]).is_file()
        assert page["tiles"] == []
    # в тестовом PDF в правом нижнем углу — штамп «Лист 5»
    assert pages["pages"][0]["sheet_title_guess"] == "Лист 5"

    # повторная загрузка того же файла не создаёт новый документ
    assert main(["add", "demo", str(FIXTURE)]) == 0
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["documents"]) == 1
    assert "уже есть" in capsys.readouterr().out


def test_rejected_file_is_not_copied(projects, monkeypatch):
    import apj.processing

    monkeypatch.setattr(apj.processing, "MAX_FILE_SIZE_MB", 0.01)  # ~10 КБ, тестовый PDF больше
    assert main(["init", "demo"]) == 0
    assert main(["add", "demo", str(FIXTURE)]) == 2
    manifest = json.loads((projects / "demo" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["documents"] == []
    assert not any((projects / "demo" / "originals").iterdir())


def test_failed_file_is_reprocessed(projects, monkeypatch):
    import apj.processing

    assert main(["init", "demo"]) == 0
    # первый разбор «падает» на шаге Docling
    monkeypatch.setattr(apj.processing, "_make_converter", lambda ocr: 1 / 0)
    assert main(["add", "demo", str(FIXTURE)]) == 2
    monkeypatch.undo()
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(projects))
    # повторный запуск того же файла разбирает его заново, без второй копии
    assert main(["add", "demo", str(FIXTURE)]) == 0
    manifest = json.loads((projects / "demo" / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["documents"]) == 1
    assert manifest["documents"][0]["versions"][0]["processing"]["state"] == "done"


def test_large_sheet_is_tiled(tmp_path):
    from apj.page_images import render_page_images

    pdf = tmp_path / "sheet.pdf"
    c = canvas.Canvas(str(pdf), pagesize=(1559, 842))  # как лист чертежа ~55 x 30 см
    c.drawString(100, 100, "plan")
    c.save()
    result = render_page_images(pdf, tmp_path / "assets", tmp_path)
    assert result[1]["grid"] == [2, 3]
    assert len(result[1]["tiles"]) == 6
    assert all((tmp_path / t["image"]).is_file() for t in result[1]["tiles"])
