"""Проверки интерфейса без браузера (streamlit.testing). Запуск: uv run pytest"""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from apj.pipeline import add_document
from apj.storage import Project

APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")
FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"


@pytest.fixture
def projects(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    return tmp_path


def run_app() -> AppTest:
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    return at


def test_create_project_and_save_context(projects):
    at = run_app()
    assert "Создайте первый проект" in at.info[0].value

    at.sidebar.text_input[0].input("Тестовый объект")
    at.sidebar.button[0].click().run()
    assert not at.exception, at.exception
    assert (projects / "testovyy-obekt" / "manifest.json").exists()
    assert at.title[0].value == "Тестовый объект"

    # вкладка «Контекст»: поля по порядку CONTEXT_FIELDS
    at.text_area(key="ctx_testovyy-obekt_goal").input("Проверить интерфейс")
    at.text_input(key="ctx_testovyy-obekt_budget").input("")  # неизвестное поле остаётся пустым
    at.button(key="FormSubmitter:context_testovyy-obekt-Сохранить контекст").click().run()
    assert not at.exception, at.exception
    context = Project(projects / "testovyy-obekt").load_context()
    assert context["goal"] == "Проверить интерфейс"
    assert context["budget"] == ""

    # «перезапуск»: новый сеанс видит сохранённое
    at2 = run_app()
    assert at2.text_area(key="ctx_testovyy-obekt_goal").value == "Проверить интерфейс"


def test_view_prepared_document(projects):
    project = Project.create("demo", "Демо")
    result = add_document(project, FIXTURE, "Тестовый документ", "Проверка", "current")
    assert result.ok

    at = run_app()
    assert not at.exception, at.exception
    page = at.selectbox(key="view_page_demo_doc-001_1")
    page.select(page.options[1]).run()  # вторая страница — с таблицей
    assert not at.exception, at.exception
    shown = " ".join(m.value for m in at.markdown)
    assert "Площадь, м²" in shown


def test_projects_do_not_mix(projects):
    a = Project.create("alpha", "Альфа")
    b = Project.create("beta", "Бета")
    a.save_context({"title": "Альфа", "goal": "цель альфы"})
    b.save_context({"title": "Бета", "goal": "цель беты"})

    at = run_app()
    at.sidebar.radio[0].set_value("beta").run()
    assert at.text_area(key="ctx_beta_goal").value == "цель беты"
    assert not any("цель альфы" in (w.value or "") for w in at.text_area)
