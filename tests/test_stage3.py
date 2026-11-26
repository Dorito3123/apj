"""Проверки этапа 3: версии документов и защита правок человека. Запуск: uv run pytest"""

import json
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from streamlit.testing.v1 import AppTest

import apj.pipeline
from apj.cli import main
from apj.pipeline import add_document, reprocess
from apj.storage import Project

FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"
APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    return Project.create("demo", "Демо")


@pytest.fixture
def fake_processing(monkeypatch):
    """Быстрая заглушка вместо Docling: «разбор» всегда падает с понятной ошибкой."""
    calls = []

    def fake(*args, progress=None, **kwargs):
        calls.append(args)
        if progress:
            progress("разбор…")
        return {"state": "error", "error": "тестовая ошибка разбора"}

    monkeypatch.setattr(apj.pipeline, "process_file", fake)
    return calls


def make_pdf(path: Path, text: str) -> Path:
    c = canvas.Canvas(str(path))
    c.drawString(100, 700, f"TEST DOCUMENT. {text}")  # стандартный шрифт без кириллицы
    c.save()
    return path


def test_new_version_is_stored_separately(project, tmp_path):
    assert add_document(project, FIXTURE, "Альбом", "Планы", "current").ok
    v2 = make_pdf(tmp_path / "album_v2.pdf", "Second version")
    result = add_document(
        project, v2, status="draft", version_of="doc-001", note="Исправлен план"
    )
    assert result.outcome == "processed"

    doc = project.load_manifest()["documents"][0]
    assert len(project.load_manifest()["documents"]) == 1
    assert [v["version"] for v in doc["versions"]] == [1, 2]
    # актуальную выбирает человек: новая версия сама актуальной не становится
    assert doc["current_version"] == 1
    v1, v2_info = doc["versions"]
    assert v1["sha256"] != v2_info["sha256"]
    assert v2_info["note"] == "Исправлен план" and v2_info["status"] == "draft"
    # оригиналы и результаты версий лежат раздельно
    assert v1["original_path"] != v2_info["original_path"]
    assert (project.root / v1["original_path"]).read_bytes() == FIXTURE.read_bytes()
    assert (project.root / v2_info["original_path"]).read_bytes() == v2.read_bytes()
    assert "prepared/doc-001/v2/" in v2_info["processing"]["outputs"]["markdown"]
    md2 = (project.root / v2_info["processing"]["outputs"]["markdown"]).read_text(encoding="utf-8")
    assert "Second version" in md2

    project.edit_document("doc-001", current_version=2)
    assert project.load_manifest()["documents"][0]["current_version"] == 2


def test_make_current_on_upload(project, tmp_path, fake_processing):
    add_document(project, FIXTURE)
    add_document(project, make_pdf(tmp_path / "v2.pdf", "v2"), version_of="doc-001", make_current=True)
    assert project.load_manifest()["documents"][0]["current_version"] == 2


def test_identical_file_as_new_version_is_not_duplicated(project, fake_processing):
    add_document(project, FIXTURE, "Альбом")
    result = add_document(project, FIXTURE, version_of="doc-001")
    # разбор у заглушки «упал», поэтому тот же оригинал разбирается заново — но без второй копии
    assert len(project.load_manifest()["documents"][0]["versions"]) == 1
    assert result.version["version"] == 1
    assert len(list((project.root / "originals" / "doc-001").iterdir())) == 1


def test_unknown_document_is_rejected_before_copy(project, fake_processing):
    with pytest.raises(ValueError, match="doc-999"):
        add_document(project, FIXTURE, version_of="doc-999")
    assert project.load_manifest()["documents"] == []
    assert not any((project.root / "originals").iterdir())
    assert fake_processing == []


def test_edits_during_processing_are_kept(project, monkeypatch):
    """Человек правит подписи, пока идёт долгий разбор: результат разбора их не затирает."""

    def slow_processing(*args, progress=None, **kwargs):
        project.edit_document("doc-001", title="Название от человека", purpose="Пояснение")
        project.edit_version("doc-001", 1, status="reference", note="Заметка")
        return {"state": "error", "error": "тестовая ошибка разбора"}

    monkeypatch.setattr(apj.pipeline, "process_file", slow_processing)
    result = add_document(project, FIXTURE, "Исходное название")
    doc = project.load_manifest()["documents"][0]
    ver = doc["versions"][0]
    assert (doc["title"], doc["purpose"]) == ("Название от человека", "Пояснение")
    assert (ver["status"], ver["note"]) == ("reference", "Заметка")
    assert ver["processing"]["error"] == "тестовая ошибка разбора"
    assert result.doc["title"] == "Название от человека"  # возвращаются свежие данные

    # повторный разбор тоже не трогает подписи и контекст проекта
    project.save_context({"title": "Демо", "goal": "цель человека"})
    reprocess(project, "doc-001", 1)
    doc = project.load_manifest()["documents"][0]
    assert doc["title"] == "Название от человека"
    assert doc["versions"][0]["note"] == "Заметка"
    assert project.load_context()["goal"] == "цель человека"


def test_edit_validation(project, fake_processing):
    add_document(project, FIXTURE)
    with pytest.raises(ValueError, match="пустым"):
        project.edit_document("doc-001", title="  ")
    with pytest.raises(ValueError, match="v5"):
        project.edit_document("doc-001", current_version=5)
    with pytest.raises(ValueError, match="статус"):
        project.edit_version("doc-001", 1, status="final")


def test_cli_versions_and_set(project, tmp_path, fake_processing, capsys):
    v2 = make_pdf(tmp_path / "v2.pdf", "v2")
    assert main(["add", "demo", str(FIXTURE), "--title", "Альбом"]) == 2  # заглушка «падает»
    assert main(["add", "demo", str(v2), "--version-of", "doc-001", "--note", "правки"]) == 2
    assert main(["add", "demo", str(v2), "--version-of", "doc-404"]) == 1

    assert main(["set", "demo", "doc-001", "--current", "2", "--title", "Альбом, ред."]) == 0
    assert main(["set", "demo", "doc-001", "--status", "draft"]) == 1  # без --version
    assert main(["set", "demo", "doc-001", "--version", "1", "--status", "reference"]) == 0
    assert main(["set", "demo", "doc-001"]) == 1  # нечего менять

    doc = json.loads((project.manifest_path).read_text(encoding="utf-8"))["documents"][0]
    assert doc["title"] == "Альбом, ред." and doc["current_version"] == 2
    assert doc["versions"][0]["status"] == "reference"
    out = capsys.readouterr().out
    assert "* doc-001 v2" in out and "что изменилось: правки" in out


def test_ui_choose_current_version(project, tmp_path, fake_processing):
    add_document(project, FIXTURE, "Альбом")
    add_document(project, make_pdf(tmp_path / "v2.pdf", "v2"), version_of="doc-001")

    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    current = next(s for s in at.selectbox if s.label == "Актуальная версия")
    assert current.value == 1
    current.set_value(2)
    at.button(key="FormSubmitter:edit_demo_doc-001-Сохранить подписи").click().run()
    assert not at.exception, at.exception
    doc = project.load_manifest()["documents"][0]
    assert doc["current_version"] == 2
    assert doc["versions"][0]["status"] == "current"  # статусы не менялись
    assert "⭐ **выбрана актуальной**" in " ".join(m.value for m in at.markdown)
