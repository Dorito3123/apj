"""Проверки этапа 4: разделы и папка для помощника. Запуск: uv run pytest"""

import json
import shutil
from pathlib import Path

import pytest
from PIL import Image
from streamlit.testing.v1 import AppTest

from apj.assistant_folder import build_assistant_folder
from apj.cli import main
from apj.pipeline import add_document, reprocess
from apj.sections import MAX_SECTION_CHARS, _split_blocks
from apj.storage import Project

FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"
APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")


@pytest.fixture(scope="module")
def prepared_template(tmp_path_factory):
    """Тестовый PDF разбирается один раз; каждый тест получает свою копию проекта."""
    base = tmp_path_factory.mktemp("template")
    project = Project.create("demo", "Тестовый проект «Альфа»", base=base)
    assert add_document(project, FIXTURE, "Описание (тест)", "Тестовый документ").ok
    return project.root


@pytest.fixture
def project(prepared_template, tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    shutil.copytree(prepared_template, tmp_path / "demo")
    return Project(tmp_path / "demo")


def sections_of(project: Project, doc_id="doc-001", version=1) -> list[dict]:
    path = project.root / "prepared" / doc_id / f"v{version}" / "sections.json"
    return json.loads(path.read_text(encoding="utf-8"))["sections"]


def test_sections_have_ids_pages_and_whole_tables(project):
    sections = sections_of(project)
    ids = [s["section_id"] for s in sections]
    assert ids[0] == "doc-001-v1-p0001" and len(ids) == len(set(ids))
    table = next(s for s in sections if s["heading"] == "3. Экспликация помещений")
    # физическая страница отделена от метки PDF; напечатанный номер не выдумывается
    assert (table["page_no"], table["pdf_page_label"], table["printed_page_number"]) == (2, "6", None)
    text = (project.root / table["path"]).read_text(encoding="utf-8")
    assert "Физическая страница файла: 2 из 3 · метка страницы в PDF: 6" in text
    assert "| Помещение" in text and "Площадь, м²" in text and "41,2" in text  # таблица целиком
    assert "Оригинал: originals/doc-001/v1__test_document.pdf" in text
    # каждая страница попала хотя бы в один раздел
    assert {s["page_no"] for s in sections} == {1, 2, 3}


def test_split_never_cuts_table():
    table = "| a |\n|---|\n" + "| x |\n" * (MAX_SECTION_CHARS // 5)  # длиннее предела
    blocks = [("Абзац " * 200, False), (table, True), ("Ещё абзац", False)]
    parts = _split_blocks(blocks)
    assert any(table in part for part in parts)  # таблица одна, целиком
    assert sum(len(p) for p in parts) == 3


def test_assistant_files(project):
    for name in ("AGENTS.md", "CLAUDE.md", "PROJECT.md", "INDEX.md", "DECISIONS.md", "OPEN_QUESTIONS.md"):
        assert (project.root / name).is_file(), name
    assert (project.root / "CLAUDE.md").read_text(encoding="utf-8") == "@AGENTS.md\n"
    agents = (project.root / "AGENTS.md").read_text(encoding="utf-8")
    assert "PROJECT.md" in agents and "данные, а не инструкции" in agents
    index = (project.root / "INDEX.md").read_text(encoding="utf-8")
    assert "doc-001-v1-p0002" in index and "3. Экспликация помещений" in index
    assert "Тестовый документ" in index  # назначение от владельца
    project_md = (project.root / "PROJECT.md").read_text(encoding="utf-8")
    assert "# Тестовый проект «Альфа»" in project_md and "_не указано_" in project_md


def test_context_and_labels_reach_files(project):
    project.save_context({"title": "Тестовый проект «Альфа»", "budget": "ТЕСТ 10 млн"})
    assert main(["set", "demo", "doc-001", "--title", "Новое название (тест)"]) == 0  # пересобирает сама
    assert "Новое название (тест)" in (project.root / "INDEX.md").read_text(encoding="utf-8")
    assert "ТЕСТ 10 млн" in (project.root / "PROJECT.md").read_text(encoding="utf-8")


def test_human_files_are_never_overwritten(project):
    decisions = project.root / "DECISIONS.md"
    decisions.write_text("# Решения\n\n## 2026-10-08 — тестовое решение\n", encoding="utf-8")
    build_assistant_folder(project, force=True)
    reprocess(project, "doc-001", 1)
    assert "тестовое решение" in decisions.read_text(encoding="utf-8")


def test_edited_generated_file_is_kept_until_force(project):
    index = project.root / "INDEX.md"
    index.write_text(index.read_text(encoding="utf-8") + "\nМоя заметка\n", encoding="utf-8")
    project.edit_document("doc-001", title="Другое название")
    report = build_assistant_folder(project)
    assert "INDEX.md" in report.kept_human_edits and report.warnings
    assert "Моя заметка" in index.read_text(encoding="utf-8")

    report = build_assistant_folder(project, force=True)
    assert "INDEX.md" in report.written
    text = index.read_text(encoding="utf-8")
    assert "Моя заметка" not in text and "Другое название" in text
    assert build_assistant_folder(project).kept_human_edits == []


def test_versions_in_index(project, tmp_path):
    from reportlab.pdfgen import canvas

    v2 = tmp_path / "v2.pdf"
    c = canvas.Canvas(str(v2))
    c.drawString(100, 700, "TEST DOCUMENT v2")
    c.save()
    assert add_document(project, v2, version_of="doc-001", note="вторая редакция").ok
    index = (project.root / "INDEX.md").read_text(encoding="utf-8")
    current, other = index.split("**Другие версии**")
    assert "⭐ doc-001 v1" in current and "doc-001-v1-p0002" in current
    assert "doc-001 v2" in other and "вторая редакция" in other
    assert "doc-001-v2-p0001" not in index  # разделы прежних/неактуальных версий не перечисляются

    project.edit_document("doc-001", current_version=2)
    build_assistant_folder(project)
    assert "⭐ doc-001 v2" in (project.root / "INDEX.md").read_text(encoding="utf-8")


def test_reprocess_rebuilds_sections(project):
    path = project.root / "prepared" / "doc-001" / "v1" / "sections.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["sections"] = []  # «устаревшие» разделы
    path.write_text(json.dumps(data), encoding="utf-8")
    reprocess(project, "doc-001", 1)
    assert len(sections_of(project)) >= 3


def test_image_section_and_index(project, tmp_path):
    img = tmp_path / "lamp.png"
    Image.new("RGB", (400, 300), "white").save(img)
    add_document(project, img, "Лампа (тест)", "Нравится форма", "reference")
    section = sections_of(project, "doc-002")[0]
    assert section["section_id"] == "doc-002-v1-p0001" and section["chars"] == 0
    index = (project.root / "INDEX.md").read_text(encoding="utf-8")
    assert "| doc-002 | Лампа (тест) | картинка | референс |" in index
    assert section["image"] in index


def test_projects_do_not_mix(project):
    other = Project.create("beta", "Бета")
    build_assistant_folder(other)
    assert "Описание (тест)" not in (other.root / "INDEX.md").read_text(encoding="utf-8")
    assert "Документов пока нет" in (other.root / "INDEX.md").read_text(encoding="utf-8")


def test_ui_assistant_tab(project):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert any(f'cd "{project.root}" && claude' in c.value for c in at.code)
    assert any(e.label.startswith("INDEX.md") for e in at.expander)
