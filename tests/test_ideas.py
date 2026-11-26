"""Проверки картинок-идей: задания и рисование через Codex. Запуск: uv run pytest

Настоящий Codex в тестах не запускается (он тратит лимиты подписки): вместо него — заглушка,
которая «рисует» серую картинку в папке задания и запоминает, какую команду ей дали.
"""

import json
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from streamlit.testing.v1 import AppTest

import apj.ideas
from apj.assistant_folder import build_assistant_folder
from apj.cli import main
from apj.ideas import IdeaError, create_task, draw, list_ideas, resolve_source, trim_margins
from apj.pipeline import add_document
from apj.search import search
from apj.storage import Project

FIXTURE = Path(__file__).parent / "fixtures" / "test_document.pdf"
APP = str(Path(__file__).parents[1] / "src" / "apj" / "app.py")


class FakeCodex:
    """Ведёт себя как `codex exec`: сохраняет файлы, названные в задании, в папку -C."""

    def __init__(self, save=True):
        self.commands = []
        self.save = save

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        folder = Path(command[command.index("-C") + 1])
        if self.save:
            for name in json.loads((folder / "task.json").read_text(encoding="utf-8"))["results"]:
                Image.new("RGB", (64, 48), "gray").save(folder / name)
        return subprocess.CompletedProcess(command, 0, stdout="Saved", stderr="")


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("APJ_PROJECTS_DIR", str(tmp_path))
    monkeypatch.setattr(apj.ideas, "codex_path", lambda: "/usr/bin/codex")
    return Project.create("demo", "Демо")


def test_trim_margins_cuts_white_border_and_frame():
    page = Image.new("RGB", (1000, 700), "white")
    draw_ = ImageDraw.Draw(page)
    draw_.rectangle((20, 20, 980, 680), outline="black", width=2)  # рамка листа
    draw_.rectangle((150, 100, 850, 600), fill=(90, 110, 80))  # визуализация
    trimmed = trim_margins(page)
    assert abs(trimmed.width - 700) < 20 and abs(trimmed.height - 500) < 20
    photo = Image.new("RGB", (800, 600), (120, 90, 60))  # фото без полей — без изменений
    assert trim_margins(photo).size == (800, 600)


def test_task_is_saved_apart_from_documents(project):
    idea = create_task(project, "лобби в тёплых тонах, латунь", variants=2)
    assert (idea["idea_id"], idea["status"], idea["mode"]) == ("idea-001", "pending", "text")
    folder = project.root / "ideas" / "idea-001"
    task_md = (folder / "TASK.md").read_text(encoding="utf-8")
    assert "лобби в тёплых тонах, латунь" in task_md and "`result-1.png`, `result-2.png`" in task_md
    assert "не документ проекта" in task_md
    assert project.load_manifest()["documents"] == []  # идея не становится документом
    assert search(project, "латунь").total == 0  # и не находится поиском по документам

    build_assistant_folder(project)
    index = (project.root / "INDEX.md").read_text(encoding="utf-8")
    assert "НЕ документы проекта" in index and "`idea-001`" in index and "ждёт рисования" in index


def test_draw_runs_codex_only_inside_task_folder(project, tmp_path):
    img = tmp_path / "room.jpg"
    Image.new("RGB", (600, 800), (150, 120, 90)).save(img)
    add_document(project, img, "Комната (тест)", status="reference")
    create_task(project, "зелёное кресло", source=resolve_source(project, "doc-001"))
    create_task(project, "с нуля: терраса")

    codex = FakeCodex()
    done = draw(project, runner=codex)
    assert [i["idea_id"] for i in done] == ["idea-001", "idea-002"]  # старые задания первыми
    edit_cmd = codex.commands[0]
    folder = project.root / "ideas" / "idea-001"
    assert edit_cmd[edit_cmd.index("-C") + 1] == str(folder)  # рабочая папка — только задание
    assert edit_cmd[edit_cmd.index("-s") + 1] == "workspace-write"
    assert edit_cmd[-2:] == ["-i", str(folder / "source.jpg")]  # -i в конце команды
    assert "$imagegen" in edit_cmd[edit_cmd.index("-C") + 2]
    assert "-i" not in codex.commands[1]  # с нуля — без исходника

    ideas = list_ideas(project)
    assert all(i["status"] == "done" for i in ideas)
    task = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    assert task["drawn"]["images"] == 1 and "Codex" in task["drawn"]["by"]
    assert draw(project, runner=codex) == []  # больше нечего рисовать

    # перерисовка не затирает прежний вариант
    draw(project, "idea-001", runner=codex)
    assert [Path(p).name for p in list_ideas(project)[-1]["images"]] == ["result-1.png", "result-2.png"]


def test_draw_reports_failure(project):
    create_task(project, "что-то")
    result = draw(project, runner=FakeCodex(save=False))
    assert result[0]["status"] == "pending"
    assert (project.root / "ideas" / "idea-001" / "codex.log").is_file()


def test_errors(project):
    add_document(project, FIXTURE)
    with pytest.raises(IdeaError, match="--page"):
        resolve_source(project, "doc-001")
    with pytest.raises(IdeaError, match="страницы 9 нет"):
        resolve_source(project, "doc-001", page_no=9)
    with pytest.raises(IdeaError, match="Опишите"):
        create_task(project, "   ")
    with pytest.raises(IdeaError, match="Нет задания"):
        draw(project, "idea-404", runner=FakeCodex())


def test_pdf_page_source(project):
    add_document(project, FIXTURE)
    idea = create_task(project, "перекрась", source=resolve_source(project, "doc-001", page_no=2))
    assert idea["source"]["page_no"] == 2 and (project.root / idea["source"]["image"]).is_file()


def test_cli(project, monkeypatch, capsys):
    codex = FakeCodex()
    monkeypatch.setattr(apj.ideas.subprocess, "run", codex)
    add_document(project, FIXTURE)
    assert main(["idea", "demo", "стены цвета шалфея", "--from", "doc-001", "--page", "1"]) == 0
    assert "ideas/idea-001/TASK.md" in capsys.readouterr().out
    assert main(["idea", "demo", "без страницы", "--from", "doc-001"]) == 2
    assert main(["draw", "demo"]) == 0
    assert "idea-001: готово" in capsys.readouterr().out
    assert main(["idea", "demo", "сразу", "--draw"]) == 0
    assert main(["ideas", "demo"]) == 0
    out = capsys.readouterr().out
    assert "правка doc-001 стр. 1  [готово]" in out and "ideas/idea-002/result-1.png" in out


def test_assistant_instructions(project):
    build_assistant_folder(project)
    agents = (project.root / "AGENTS.md").read_text(encoding="utf-8")
    settings = json.loads((project.root / ".claude" / "settings.json").read_text(encoding="utf-8"))
    assert 'idea . "описание"' in agents and "draw ." in agents
    assert "не записывай в `DECISIONS.md`" in agents
    allowed = settings["permissions"]["allow"]
    assert any(r.endswith(" draw:*)") for r in allowed) and any(r.endswith(" idea:*)") for r in allowed)


def test_ui_ideas_gallery(project):
    create_task(project, "тестовая идея")
    draw(project, runner=FakeCodex())
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert any("idea-001" in m.value and "готово" in m.value for m in at.markdown)
    assert any("тестовая идея" in c.value for c in at.caption)
