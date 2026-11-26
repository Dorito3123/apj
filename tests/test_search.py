"""Проверки поиска (этап 5). Запуск: uv run pytest"""

import json
import shutil
from pathlib import Path

import pytest
from reportlab.pdfgen import canvas
from streamlit.testing.v1 import AppTest

from apj.cli import main
from apj.pipeline import add_document
from apj.search import format_result, search, tokenize
from apj.storage import Project

FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"
APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")


@pytest.fixture(scope="module")
def prepared_template(tmp_path_factory):
    base = tmp_path_factory.mktemp("template")
    project = Project.create("demo", "Тестовый проект «Альфа»", base=base)
    assert add_document(project, FIXTURE, "Описание (тест)", "Экспликация и цели").ok
    return project.root


@pytest.fixture
def project(prepared_template, tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    shutil.copytree(prepared_template, tmp_path / "demo")
    return Project(tmp_path / "demo")


def test_normalization():
    # формы слова, ё, десятичная запятая, шифры, латинские двойники кириллицы (OCR)
    assert tokenize("ванной") == tokenize("ванна")
    assert tokenize("Ёлка") == tokenize("елка")
    assert tokenize("18,5") == tokenize("18.5")
    assert tokenize("2700K") == tokenize("2700К")  # латинская K и русская К
    assert tokenize("К3К1/03") == ["к3к1", "03"]
    assert tokenize("Kомната") == tokenize("комната")  # латинская K внутри русского слова


def test_finds_fact_with_source(project):
    result = search(project, "площадь помещений типа B")
    hit = result.hits[0]
    assert hit.section["section_id"] == "doc-001-v1-p0002"
    assert (hit.section["page_no"], hit.section["pdf_page_label"]) == (2, "6")
    assert "27,0" in hit.snippet
    text = format_result(result)
    assert "[doc-001 v1, стр. 2 (метка PDF 6), doc-001-v1-p0002] ⭐" in text


def test_word_forms_and_labels(project):
    assert search(project, "помещение").total >= 1  # в тексте «помещений»
    # подписи владельца (назначение документа) тоже ищутся
    assert search(project, "экспликация").hits[0].doc["doc_id"] == "doc-001"
    assert search(project, "несуществующееслово").total == 0


def test_snippet_is_limited_and_keeps_table_header(project):
    long_text = "Вступление. " * 100 + "\n\n| Помещение | Площадь, м² |\n|---|---|\n"
    long_text += "".join(f"| Тип {i} | {i},0 |\n" for i in range(60)) + "| Кладовая | 99,9 |\n"
    from apj.search import _snippet

    snippet = _snippet(long_text, tokenize("кладовая"), 200)
    assert "Кладовая" in snippet and "Площадь, м²" in snippet  # заголовок таблицы добавлен
    assert len(snippet) < 400


def test_paging_and_history(project, tmp_path):
    v2 = tmp_path / "v2.pdf"
    c = canvas.Canvas(str(v2))
    c.drawString(100, 700, "TEST DOCUMENT version two: courtyard")
    c.save()
    add_document(project, v2, version_of="doc-001")  # не актуальная
    assert search(project, "courtyard").total == 0  # по умолчанию только актуальные
    hist = search(project, "courtyard", history=True)
    assert hist.total == 1 and not hist.hits[0].is_current
    assert "(не актуальная версия)" in format_result(hist)

    first = search(project, "тестовый документ проект", limit=1)
    assert first.total > 1 and "--skip 1" in format_result(first, "demo")
    second = search(project, "тестовый документ проект", limit=1, skip=1)
    assert second.hits[0].section["section_id"] != first.hits[0].section["section_id"]


def test_cli_search(project, capsys):
    assert main(["search", "demo", "высота типа C", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["hits"][0]["section_id"] == "doc-001-v1-p0002"
    assert "3,3" in data["hits"][0]["snippet"]


def test_ui_search(project):
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    at.text_input(key="q_demo").input("площадь")
    at.button(key="FormSubmitter:search_demo-Найти").click().run()
    assert not at.exception, at.exception
    assert any("doc-001-v1-p0002" in m.value for m in at.markdown)


def test_assistant_files_mention_search(project):
    agents = (project.root / "AGENTS.md").read_text(encoding="utf-8")
    settings = json.loads((project.root / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert 'search . "запрос"' in agents
    assert settings["permissions"]["allow"][0].endswith(" search:*)")
