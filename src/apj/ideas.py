"""Картинки-идеи: задание пишет Apj (или помощник Claude через Apj), рисует Codex по подписке ChatGPT.

Путь:
  apj idea  -> ideas/idea-NNN/TASK.md (+ task.json, + source.jpg, если переделываем картинку)
  apj draw  -> codex exec в папке задания: встроенный инструмент рисования (gpt-image-2)
               сохраняет result-1.png, result-2.png … в ту же папку
  Claude    -> смотрит результаты (список — в INDEX.md), обсуждает с владельцем.

Codex запускается с песочницей workspace-write и рабочей папкой = папка задания: писать он может
только туда, остальной проект не трогает. API-ключ не нужен — используется вход в Codex через ChatGPT;
рисование расходует лимиты подписки (одна картинка — как 3–5 обычных запросов к Codex).

Результат — ИДЕЯ, а не документ проекта: хранится отдельно, в поиск по документам не попадает.
"""

import json
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from apj.page_images import open_upright
from apj.storage import Project, now_iso, write_json_atomic

IDEAS_DIR = "ideas"
MAX_VARIANTS = 4
SOURCE_LONG_EDGE_PX = 1536  # исходник для правки: деталей хватает, файл не слишком тяжёлый
CODEX_TIMEOUT_S = 15 * 60
RESULT_RE = re.compile(r"result-(\d+)\.(png|jpg|jpeg|webp)$", re.IGNORECASE)


class IdeaError(Exception):
    """Понятная причина, по которой задание нельзя создать или выполнить."""


@dataclass
class Source:
    """Исходная картинка для режима «переделать»."""

    image: Image.Image
    ref: dict  # {"doc_id", "version", "title", "page_no"}


# ---------- исходная картинка ----------


def resolve_source(project: Project, doc_id: str, page_no: int | None = None) -> Source:
    """Страница документа (актуальная версия) или файл-картинка проекта."""
    manifest = project.load_manifest()
    doc = project.find_doc(manifest, doc_id)
    ver = next(v for v in doc["versions"] if v["version"] == doc["current_version"])
    original = project.root / ver["original_path"]
    ref = {"doc_id": doc_id, "version": ver["version"], "title": doc["title"]}
    if original.suffix.lower() == ".pdf":
        if page_no is None:
            raise IdeaError(f"{doc_id} — PDF: укажите страницу (--page N).")
        image = _render_pdf_page(original, page_no)
        ref["page_no"] = page_no
    else:
        image = open_upright(original)
        ref["page_no"] = 1
    return Source(trim_margins(image.convert("RGB")), ref)


def _render_pdf_page(pdf_path: Path, page_no: int) -> Image.Image:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        if not 1 <= page_no <= len(pdf):
            raise IdeaError(f"В документе {len(pdf)} стр., страницы {page_no} нет.")
        page = pdf[page_no - 1]
        image = page.render(scale=SOURCE_LONG_EDGE_PX / max(page.get_size())).to_pil()
        page.close()
        return image
    finally:
        pdf.close()


def trim_margins(image: Image.Image, white: int = 235, min_fill: float = 0.3) -> Image.Image:
    """Срезает белые поля и рамку листа вокруг визуализации.

    Столбцы/строки, где «не белых» пикселей больше min_fill, — содержимое. Берём самый длинный
    сплошной отрезок таких столбцов и строк: тонкие линии рамки — отдельные короткие отрезки
    и отбрасываются. Фото без полей возвращается как есть.
    """
    gray = image.convert("L")
    w, h = gray.size
    small = gray.resize((max(1, w // 4), max(1, h // 4)))  # быстрее и устойчивее к шуму
    sw, sh = small.size
    px = small.load()
    dark = [[px[x, y] < white for x in range(sw)] for y in range(sh)]
    cols = [sum(dark[y][x] for y in range(sh)) / sh > min_fill for x in range(sw)]
    rows = [sum(dark[y][x] for x in range(sw)) / sw > min_fill for y in range(sh)]
    x0, x1 = _longest_run(cols)
    y0, y1 = _longest_run(rows)
    if x1 - x0 < sw * 0.3 or y1 - y0 < sh * 0.3:  # явного блока нет — не режем
        return image
    return image.crop((x0 * w // sw, y0 * h // sh, x1 * w // sw, y1 * h // sh))


def _longest_run(flags: list[bool]) -> tuple[int, int]:
    best, best_len, start = (0, len(flags)), 0, None
    for i, flag in enumerate(flags + [False]):
        if flag and start is None:
            start = i
        elif not flag and start is not None:
            if i - start > best_len:
                best, best_len = (start, i), i - start
            start = None
    return best


# ---------- задание ----------


def create_task(project: Project, prompt: str, source: Source | None = None, variants: int = 1) -> dict:
    """Создаёт ideas/idea-NNN/ с TASK.md, task.json и (для правки) source.jpg."""
    if not prompt.strip():
        raise IdeaError("Опишите, что нарисовать или что изменить.")
    variants = max(1, min(variants, MAX_VARIANTS))
    folder = _new_idea_dir(project)
    if source is not None:
        source.image.save(folder / "source.jpg", quality=92)
    task = {
        "idea_id": folder.name,
        "kind": "generated_idea",  # НЕ документ проекта
        "created_at": now_iso(),
        "mode": "edit" if source else "text",
        "prompt": prompt.strip(),
        "variants": variants,
        "source": {**source.ref, "image": project.rel(folder / "source.jpg")} if source else None,
        "results": [f"result-{i}.png" for i in range(1, variants + 1)],
        "drawn": None,  # заполняет apj draw: кем, когда, сколько длилось
    }
    write_json_atomic(folder / "task.json", task)
    (folder / "TASK.md").write_text(render_task_md(task), encoding="utf-8")
    return idea_info(project, folder)


def render_task_md(task: dict) -> str:
    """Задание для Codex — и понятное человеку описание идеи."""
    src = task.get("source")
    lines = [
        f"# {task['idea_id']} — задание на картинку-идею",
        "",
        "> ИДЕЯ для обсуждения, не документ проекта. Размеры и материалы на картинке не из документов.",
        "",
        "## Что нарисовать",
        "",
        task["prompt"],
        "",
    ]
    if src:
        where = f"{src['doc_id']} v{src['version']} «{src['title']}», стр. {src['page_no']}"
        lines += [
            "## Исходник",
            "",
            f"`source.jpg` в этой папке ({where}). Это **правка** исходника: сохрани ракурс, планировку,",
            "пропорции и всё, что не просили изменить; меняй только то, что описано выше.",
            "",
        ]
    names = ", ".join(f"`{name}`" for name in task["results"])
    lines += [
        "## Результат",
        "",
        f"Нарисуй {task['variants']} вариант(а) — разные трактовки одного описания — и сохрани в эту папку: {names}.",
        "Фотореалистично, если в описании не сказано иное. Не меняй и не удаляй другие файлы.",
        "",
    ]
    return "\n".join(lines)


def _new_idea_dir(project: Project) -> Path:
    base = project.root / IDEAS_DIR
    base.mkdir(exist_ok=True)
    numbers = [int(m.group(1)) for p in base.iterdir() if (m := re.fullmatch(r"idea-(\d+)", p.name))]
    path = base / f"idea-{max(numbers, default=0) + 1:03d}"
    path.mkdir()
    return path


# ---------- состояние ----------


def idea_info(project: Project, folder: Path) -> dict:
    """task.json + фактически лежащие в папке результаты и статус."""
    task = json.loads((folder / "task.json").read_text(encoding="utf-8"))
    found = sorted(
        (p for p in folder.iterdir() if RESULT_RE.fullmatch(p.name)),
        key=lambda p: int(RESULT_RE.fullmatch(p.name).group(1)),
    )
    task["images"] = [project.rel(p) for p in found]
    task["status"] = "done" if found else "pending"
    task["folder"] = project.rel(folder)
    return task


def list_ideas(project: Project) -> list[dict]:
    """Все идеи проекта, новые сверху."""
    base = project.root / IDEAS_DIR
    if not base.is_dir():
        return []
    folders = [p.parent for p in base.glob("idea-*/task.json")]
    return [idea_info(project, f) for f in sorted(folders, key=lambda p: p.name, reverse=True)]


# ---------- рисование через Codex ----------


def codex_path() -> str:
    path = shutil.which("codex") or ("/opt/homebrew/bin/codex" if Path("/opt/homebrew/bin/codex").is_file() else None)
    if not path:
        raise IdeaError(
            "Codex не установлен. Установите: brew install --cask codex, затем войдите: codex login "
            "(через аккаунт ChatGPT)."
        )
    return path


def codex_instruction(task: dict) -> str:
    names = ", ".join(task["results"])
    edit = (
        " Это правка приложенной картинки source.jpg: сохрани ракурс, планировку и всё, что не просили менять."
        if task["source"]
        else ""
    )
    return (
        f"$imagegen Выполни задание из файла TASK.md в текущей папке: нарисуй {task['variants']} "
        f"вариант(а) встроенным инструментом рисования.{edit} Описание: {task['prompt']}\n"
        f"Сохрани результаты в текущую папку под именами: {names}. Другие файлы не меняй и не удаляй. "
        "В конце перечисли сохранённые файлы."
    )


def draw(project: Project, idea_id: str | None = None, progress=None, runner=None) -> list[dict]:
    """Рисует невыполненные задания (или одно idea_id) через Codex. Возвращает обновлённые идеи.

    runner — подменяется в тестах, чтобы не тратить лимиты подписки.
    """
    report = progress or (lambda _msg: None)
    runner = runner or subprocess.run  # берём в момент вызова — так его можно подменить в тестах
    ideas = [i for i in list_ideas(project) if (i["idea_id"] == idea_id if idea_id else i["status"] == "pending")]
    if idea_id and not ideas:
        raise IdeaError(f"Нет задания {idea_id}.")
    if not ideas:
        return []
    codex = codex_path()
    done = []
    for idea in reversed(ideas):  # старые задания первыми
        folder = project.root / idea["folder"]
        task = json.loads((folder / "task.json").read_text(encoding="utf-8"))
        # перерисовка не затирает прежние варианты: новые получают следующие номера
        last = max((int(RESULT_RE.fullmatch(Path(p).name).group(1)) for p in idea["images"]), default=0)
        task["results"] = [f"result-{last + i}.png" for i in range(1, task["variants"] + 1)]
        # задание обновляем ДО запуска: Codex читает TASK.md и должен увидеть новые имена файлов
        write_json_atomic(folder / "task.json", task)
        (folder / "TASK.md").write_text(render_task_md(task), encoding="utf-8")
        report(f"{idea['idea_id']}: Codex рисует {task['variants']} вариант(а) (~1–1,5 мин на картинку)…")
        command = [
            codex, "exec",
            "--skip-git-repo-check",
            "-s", "workspace-write",  # писать можно только в папку задания
            "-C", str(folder),
            codex_instruction(task),
        ]  # fmt: skip
        if task["source"]:
            command += ["-i", str(folder / "source.jpg")]  # -i в конце: он принимает несколько файлов
        started = time.monotonic()
        try:
            run = runner(command, capture_output=True, text=True, timeout=CODEX_TIMEOUT_S * task["variants"])
            log, code = (run.stdout or "") + (run.stderr or ""), run.returncode
        except subprocess.TimeoutExpired:
            log, code = "превышено время ожидания", -1
        (folder / "codex.log").write_text(log, encoding="utf-8")
        info = idea_info(project, folder)
        task["drawn"] = {
            "by": "Codex (вход через ChatGPT), встроенный инструмент рисования",
            "finished_at": now_iso(),
            "duration_s": round(time.monotonic() - started, 1),
            "exit_code": code,
            "images": len(info["images"]),
        }
        write_json_atomic(folder / "task.json", task)
        if info["images"]:
            report(f"{idea['idea_id']}: готово — " + ", ".join(info["images"]))
        else:
            report(f"{idea['idea_id']}: Codex не сохранил картинки (код {code}). Подробности: {info['folder']}/codex.log")
        done.append(idea_info(project, folder))
    return done
