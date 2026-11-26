"""Запуск из терминала.

Примеры:
  uv run apj ui                      # интерфейс в браузере
  uv run apj init test-demo --title "Тестовый проект"
  uv run apj add test-demo tests/fixtures/test_document.pdf --purpose "Проверка разбора"
  uv run apj add test-demo ~/Desktop/lamp.png --status reference --purpose "Нравится лампа"
  uv run apj add test-demo new.pdf --version-of doc-001 --note "Исправлен план 2 этажа" --make-current
  uv run apj set test-demo doc-001 --current 1          # выбрать актуальную версию
  uv run apj set test-demo doc-001 --version 2 --status draft
  uv run apj show test-demo
  uv run apj build test-demo                             # пересобрать INDEX.md, AGENTS.md …
  uv run apj search test-demo "площадь номера"           # фрагменты с источниками
  uv run apj idea test-demo "стены — терракота" --from doc-002 --draw   # идея: рисует ChatGPT через Codex
"""

import argparse
import json
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from apj.config import MAX_FILE_SIZE_MB, MAX_PAGES, projects_dir
from apj.assistant_folder import build_assistant_folder
from apj.pipeline import STATUS_LABELS, add_document, refresh_assistant_folder
from apj.ideas import MAX_VARIANTS, IdeaError, create_task, draw, list_ideas, resolve_source
from apj.search import DEFAULT_LIMIT, SNIPPET_CHARS, as_json, format_result, search
from apj.storage import Project


def cmd_init(args) -> int:
    project = Project.create(args.slug, args.title)
    refresh_assistant_folder(project, print)
    print(f"Проект создан: {project.root}")
    return 0


def cmd_add(args) -> int:
    project = Project.open(args.project)
    src = Path(args.file).expanduser().resolve()
    if not src.is_file():
        print(f"Файл не найден: {src}", file=sys.stderr)
        return 1

    result = add_document(
        project,
        src,
        args.title,
        args.purpose,
        args.status,
        ocr=args.ocr,
        progress=print,
        version_of=args.version_of,
        note=args.note,
        make_current=args.make_current,
    )
    if not result.ok:
        print(f"ОШИБКА: {result.message}", file=sys.stderr)
        return 2
    print(result.message)
    doc, ver = result.doc, result.version
    if doc["current_version"] != ver["version"]:
        print(
            f"Актуальной остаётся v{doc['current_version']}. Выбрать эту: "
            f"apj set {args.project} {doc['doc_id']} --current {ver['version']}"
        )
    if result.outcome == "processed":
        for w in result.version["processing"]["warnings"]:
            print(f"Предупреждение: {w}")
        print(f"Результаты: {result.version['processing']['outputs']['pages']}")
    return 0


def cmd_show(args) -> int:
    project = Project.open(args.project)
    manifest = project.load_manifest()
    print(f"Проект: {project.load_context()['title']}  ({project.root})")
    if not manifest["documents"]:
        print("  Документов пока нет.")
    for doc in manifest["documents"]:
        for ver in doc["versions"]:
            p = ver["processing"]
            mark = "*" if ver["version"] == doc["current_version"] else " "
            line = f" {mark} {doc['doc_id']} v{ver['version']} [{ver['status']}] {doc['title']} — {p['state']}"
            if p["state"] == "done" and p.get("kind") == "image":
                ocr = p.get("ocr") if isinstance(p.get("ocr"), dict) else {}
                line += f", картинка {p['width_px']}×{p['height_px']} px"
                if ocr.get("state") == "done":
                    line += f", строк текста (OCR): {ocr['lines']}"
            elif p["state"] == "done":
                line += f", страниц {p['page_count']}, таблиц {p['tables']}"
                ocr = p.get("ocr") if isinstance(p.get("ocr"), dict) else {}
                if ocr.get("state") == "done":
                    line += f", OCR страниц: {ocr['pages']}"
            elif p.get("error"):
                line += f": {p['error']}"
            print(line)
            if ver.get("note"):
                print(f"      что изменилось: {ver['note']}")
    print("  (* — актуальная версия)")
    return 0


def cmd_set(args) -> int:
    """Правит подписи человека — без повторного разбора."""
    project = Project.open(args.project)
    changes = (args.title, args.purpose, args.current, args.status, args.note)
    if all(value is None for value in changes):
        print("Нечего менять: укажите --title, --purpose, --current, --status или --note.", file=sys.stderr)
        return 1
    if args.title is not None or args.purpose is not None or args.current is not None:
        project.edit_document(
            args.doc_id, title=args.title, purpose=args.purpose, current_version=args.current
        )
    if args.status is not None or args.note is not None:
        if args.version is None:
            print("Для --status и --note укажите --version N.", file=sys.stderr)
            return 1
        project.edit_version(args.doc_id, args.version, status=args.status, note=args.note)
    refresh_assistant_folder(project, print)
    print("Сохранено.")
    return cmd_show(args)


def cmd_search(args) -> int:
    project = Project.open(args.project)
    result = search(
        project,
        args.query,
        limit=args.limit,
        skip=args.skip,
        history=args.history,
        doc_id=args.doc,
        snippet_chars=args.chars,
    )
    if args.json:
        print(json.dumps(as_json(result), ensure_ascii=False, indent=2))
    else:
        print(format_result(result, args.project), end="")
    return 0


def cmd_idea(args) -> int:
    """Задание на картинку-идею: с нуля или правка страницы/картинки проекта."""
    project = Project.open(args.project)
    try:
        source = resolve_source(project, args.from_doc, args.page) if args.from_doc else None
        idea = create_task(project, args.prompt, source=source, variants=args.variants)
    except IdeaError as e:
        print(f"ОШИБКА: {e}", file=sys.stderr)
        return 2
    print(f"Задание создано: {idea['folder']}/TASK.md")
    if args.draw:
        return _draw(project, idea["idea_id"])
    refresh_assistant_folder(project, print)
    print(f"Нарисовать: apj draw {args.project}")
    return 0


def cmd_draw(args) -> int:
    """Рисует ждущие задания через Codex (по подписке ChatGPT)."""
    return _draw(Project.open(args.project), args.idea_id)


def _draw(project: Project, idea_id: str | None) -> int:
    try:
        ideas = draw(project, idea_id, progress=print)
    except IdeaError as e:
        print(f"ОШИБКА: {e}", file=sys.stderr)
        return 2
    refresh_assistant_folder(project, print)
    if not ideas:
        print("Нет заданий, ждущих рисования.")
        return 0
    return 0 if all(i["images"] for i in ideas) else 2


def cmd_ideas(args) -> int:
    project = Project.open(args.project)
    ideas = list_ideas(project)
    if not ideas:
        print('Идей пока нет. Создать: apj idea <проект> "описание"')
    for idea in ideas:
        src = idea.get("source")
        origin = f"правка {src['doc_id']} стр. {src['page_no']}" if src else "с нуля"
        state = "готово" if idea["status"] == "done" else "ждёт рисования"
        print(f"{idea['idea_id']}  {idea['created_at'][:16].replace('T', ' ')}  {origin}  [{state}]  «{idea['prompt'][:70]}»")
        for path in idea["images"]:
            print(f"    {path}")
    return 0


def cmd_build(args) -> int:
    """Пересобирает папку для помощника (обычно это происходит само после изменений)."""
    project = Project.open(args.project)
    report = build_assistant_folder(project, force=args.force)
    if report.sections_built:
        print("Построены разделы: " + ", ".join(report.sections_built))
    for label, names in (
        ("Обновлены", report.written),
        ("Без изменений", report.unchanged),
        ("Созданы шаблоны", report.created),
    ):
        if names:
            print(f"{label}: {', '.join(names)}")
    for w in report.warnings:
        print(f"Предупреждение: {w}", file=sys.stderr)
    print(f"\nКонсультация: cd {project.root} && claude")
    return 0


def cmd_ui(args) -> int:
    """Запускает интерфейс Streamlit только для этого компьютера и открывает браузер."""
    app = Path(__file__).with_name("app.py")
    url = f"http://127.0.0.1:{args.port}"
    command = [
        sys.executable, "-m", "streamlit", "run", str(app),
        "--server.address", "127.0.0.1",  # недоступно из сети, только с этого компьютера
        "--server.port", str(args.port),
        "--server.maxUploadSize", str(MAX_FILE_SIZE_MB),  # по умолчанию Streamlit пускает 200 МБ
        "--server.headless", "true",  # без вопроса про e-mail при первом запуске
        "--browser.gatherUsageStats", "false",  # не отправлять статистику использования
    ]  # fmt: skip
    server = subprocess.Popen(command)
    try:
        if _wait_until_ready(url, server):
            print(f"Интерфейс: {url}  (остановить — Ctrl+C)")
            if not args.no_browser:
                webbrowser.open(url)
        return server.wait()
    except KeyboardInterrupt:
        server.terminate()
        return server.wait()


def _wait_until_ready(url: str, server: subprocess.Popen, timeout_s: float = 60) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline and server.poll() is None:
        try:
            with urllib.request.urlopen(f"{url}/_stcore/health", timeout=1):
                return True
        except OSError:
            time.sleep(0.3)
    return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="apj",
        description=(
            f"Локальный подготовщик PDF и картинок (PNG, JPG). Проекты: {projects_dir()} "
            f"(меняется переменной APJ_PROJECTS_DIR). "
            f"Пределы: {MAX_FILE_SIZE_MB} МБ и {MAX_PAGES} страниц на файл."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ui", help="открыть интерфейс в браузере")
    p.add_argument("--port", type=int, default=8501)
    p.add_argument("--no-browser", action="store_true", help="не открывать браузер автоматически")
    p.set_defaults(func=cmd_ui)

    p = sub.add_parser("init", help="создать проект")
    p.add_argument("slug", help="короткое имя папки, например hotel-a")
    p.add_argument("--title", default="", help="название проекта")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("add", help="добавить файл (PDF, PNG, JPG) в проект и разобрать")
    p.add_argument("project", help="имя проекта или путь к его папке")
    p.add_argument("file", help="путь к PDF, PNG или JPG")
    p.add_argument("--title", default="", help="название документа (по умолчанию — имя файла)")
    p.add_argument("--purpose", default="", help="что это за документ и зачем он нужен")
    p.add_argument(
        "--status",
        choices=list(STATUS_LABELS),
        default="current",
        help="current — актуальная версия, draft — черновик, reference — референс",
    )
    p.add_argument(
        "--ocr",
        action="store_true",
        help="OCR внутри Docling — для сканов с таблицами (страницы без текста распознаются и без него)",
    )
    p.add_argument("--version-of", metavar="DOC_ID", help="это новая версия документа, например doc-001")
    p.add_argument("--note", default="", help="что изменилось в этой версии")
    p.add_argument(
        "--make-current", action="store_true", help="сразу выбрать новую версию актуальной"
    )
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("set", help="изменить подписи документа или выбрать актуальную версию")
    p.add_argument("project")
    p.add_argument("doc_id", help="например doc-001")
    p.add_argument("--title", help="новое название документа")
    p.add_argument("--purpose", help="новое назначение документа")
    p.add_argument("--current", type=int, metavar="N", help="выбрать версию N актуальной")
    p.add_argument("--version", type=int, metavar="N", help="версия для --status и --note")
    p.add_argument("--status", choices=list(STATUS_LABELS))
    p.add_argument("--note", help="что изменилось в этой версии")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser("search", help="найти фрагменты с источниками")
    p.add_argument("project", help="имя проекта или путь к его папке («.» — текущая папка)")
    p.add_argument("query", help="слова для поиска")
    p.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="сколько результатов показать (до 20)")
    p.add_argument("--skip", type=int, default=0, help="пропустить первые N (следующая страница результатов)")
    p.add_argument("--history", action="store_true", help="искать и в неактуальных версиях")
    p.add_argument("--doc", metavar="DOC_ID", help="искать только в одном документе")
    p.add_argument("--chars", type=int, default=SNIPPET_CHARS, help="длина фрагмента (до 2000)")
    p.add_argument("--json", action="store_true", help="вывод в JSON")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("idea", help="задание на картинку-идею (рисует ChatGPT через Codex)")
    p.add_argument("project", help="имя проекта или путь к его папке («.» — текущая папка)")
    p.add_argument("prompt", help="что нарисовать или что изменить в исходнике")
    p.add_argument("--from", dest="from_doc", metavar="DOC_ID", help="правка документа: страницы PDF или картинки")
    p.add_argument("--page", type=int, help="страница PDF для --from")
    p.add_argument("--variants", type=int, default=1, help=f"сколько вариантов (до {MAX_VARIANTS})")
    p.add_argument("--draw", action="store_true", help="сразу нарисовать через Codex")
    p.set_defaults(func=cmd_idea)

    p = sub.add_parser("draw", help="нарисовать ждущие задания через Codex (подписка ChatGPT)")
    p.add_argument("project")
    p.add_argument("idea_id", nargs="?", help="только это задание (можно перерисовать готовое)")
    p.set_defaults(func=cmd_draw)

    p = sub.add_parser("ideas", help="список картинок-идей и заданий")
    p.add_argument("project")
    p.set_defaults(func=cmd_ideas)

    p = sub.add_parser("build", help="пересобрать папку для помощника (INDEX.md, AGENTS.md …)")
    p.add_argument("project")
    p.add_argument(
        "--force", action="store_true", help="перезаписать и файлы программы, изменённые вручную"
    )
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("show", help="показать документы проекта")
    p.add_argument("project")
    p.set_defaults(func=cmd_show)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (FileNotFoundError, FileExistsError, ValueError) as e:
        print(f"ОШИБКА: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
