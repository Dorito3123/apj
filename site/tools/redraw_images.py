"""Перерисовать временные кадры сайта через Codex (рисует ChatGPT по подписке).

Сейчас на сайте три временных кадра, собранных локально, без нейросети:
  living-after   — гостиная с местом для чтения (коллаж из текстур),
  living-sketch  — её карандашный набросок (фильтр),
  exterior-sketch — набросок дома у воды (фильтр).
Скрипт просит Codex нарисовать их по-настоящему, правкой уже готовых кадров (тот же ракурс),
и кладёт результат в site/img/ в WebP вместе с миниатюрами.

Запуск (из корня репозитория):
  uv run python site/tools/redraw_images.py              # все три
  uv run python site/tools/redraw_images.py living-after # один

Нужен codex (brew install --cask codex) и вход через ChatGPT: codex login.
Одна картинка — около минуты и как 3–5 обычных запросов к Codex из лимита подписки.
После перерисовки гостиной проверьте метки 1–3 на кадрах в демо (index.html, style="--x:…;--y:…").
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image

SITE = Path(__file__).resolve().parents[1]
IMG = SITE / "img"
THUMB = (320, 214)

TASKS = {
    "living-after": (
        "living-before",
        "Keep EXACTLY the same camera angle, room, glass walls, view of the lake, ceiling, floor, stone wall, "
        "fireplace, sofa, coffee table, rug and lighting. Change ONLY the left glass wall: add a built-in reading "
        "bench of oiled oak that runs along the whole left glass wall into the glass corner, 60 cm deep and 45 cm "
        "high, with open book niches filled with books along its front, a thick seat cushion in warm off-white "
        "linen, two cushions in muted deep blue linen leaning on the glass, a folded wool throw, and a slim reading "
        "lamp with a brushed-copper shade standing at the corner end of the bench. Photorealistic, the same "
        "photographic style and light. No people, no text.",
    ),
    "living-sketch": (
        "living-after",
        "Turn this exact image into an architect's hand-drawn concept sketch of exactly the same view and "
        "composition: confident graphite and fine ink lines on warm off-white drawing paper, loose hatching for "
        "shadows, light transparent watercolour washes only on the oak reading bench (warm wood, muted blue "
        "cushions) and a faint blue wash on the lake; the rest stays a line drawing. Keep the perspective and every "
        "object in the same place. No text, no letters, no numbers, no signature.",
    ),
    "exterior-sketch": (
        "hero",
        "Turn this exact image into an architect's hand-drawn concept sketch of exactly the same view and "
        "composition: confident graphite and fine ink lines on warm off-white drawing paper, loose hatching for "
        "shadows and reflections, light transparent watercolour washes — warm wood on the facade, grey on the "
        "stone, a soft blue on the water and sky. Large areas of paper stay white. Keep the perspective and every "
        "element in the same place. No text, no letters, no numbers, no signature.",
    ),
}


def codex_path() -> str:
    path = shutil.which("codex") or "/opt/homebrew/bin/codex"
    if not Path(path).is_file():
        sys.exit("Codex не найден. Установите: brew install --cask codex, затем codex login.")
    return path


def redraw(name: str) -> None:
    source, prompt = TASKS[name]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        Image.open(IMG / f"{source}.webp").convert("RGB").save(work / "source.png")
        instruction = (
            "$imagegen Edit the attached image source.png with the built-in image generation tool "
            f"(image edit, keep size 1536x1024) and save the result as {name}.png in the current folder.\n\n"
            f"{prompt}\n\nDo not create or modify any other files. At the end, list the saved file."
        )
        print(f"{name}: Codex рисует (около минуты)…", flush=True)
        run = subprocess.run(
            [codex_path(), "exec", "--skip-git-repo-check", "-s", "workspace-write", "-C", str(work),
             instruction, "-i", str(work / "source.png")],
            stdin=subprocess.DEVNULL,  # иначе codex ждёт ввода и висит
            capture_output=True,
            text=True,
            timeout=15 * 60,
        )  # fmt: skip
        result = work / f"{name}.png"
        if not result.exists():
            tail = "\n".join((run.stdout + run.stderr).strip().splitlines()[-5:])
            sys.exit(f"{name}: Codex не сохранил картинку (код {run.returncode}).\n{tail}")
        im = Image.open(result).convert("RGB")
        im.save(IMG / f"{name}.webp", "WEBP", quality=78, method=6)
        if (IMG / f"{name}-thumb.webp").exists():
            thumb = im.copy()
            thumb.thumbnail(THUMB, Image.LANCZOS)
            thumb.save(IMG / f"{name}-thumb.webp", "WEBP", quality=80, method=6)
        print(f"{name}: готово — site/img/{name}.webp {im.size}")


if __name__ == "__main__":
    names = sys.argv[1:] or list(TASKS)  # порядок важен: набросок гостиной рисуется по новой визуализации
    unknown = [n for n in names if n not in TASKS]
    if unknown:
        sys.exit(f"Неизвестные кадры: {', '.join(unknown)}. Есть: {', '.join(TASKS)}.")
    for n in names:
        redraw(n)
