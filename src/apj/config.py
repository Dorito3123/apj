"""Общие настройки: где лежат проекты и какие ограничения действуют.

Все ограничения собраны здесь, чтобы их было легко найти и показать пользователю.
"""

import os
from importlib.metadata import version
from pathlib import Path

from apj import __version__

# Папка с пользовательскими проектами. Специально ВНЕ папки разработки:
# Claude Code (CLAUDE.md) и Codex (AGENTS.md) читают инструкции из родительских папок, и инструкции для разработки
# не должны попадать в консультации по проекту.
DEFAULT_PROJECTS_DIR = Path.home() / "ApjProjects"


def projects_dir() -> Path:
    return Path(os.environ.get("APJ_PROJECTS_DIR", DEFAULT_PROJECTS_DIR)).expanduser()


# Ограничения, рассчитанные на MacBook Pro M4 с 16 ГБ памяти.
# Docling разбирает страницы пакетами, но очень большие файлы всё равно
# долго обрабатываются и занимают много памяти — поэтому пределы явные.
# Размер файла сам по себе память почти не нагружает: PDF с крупными
# визуализациями весит сотни МБ при нескольких десятках страниц. Важнее число страниц.
# Пределы можно поменять без правки кода: APJ_MAX_FILE_MB, APJ_MAX_PAGES.
MAX_FILE_SIZE_MB = int(os.environ.get("APJ_MAX_FILE_MB", 1024))
MAX_PAGES = int(os.environ.get("APJ_MAX_PAGES", 300))
DOCUMENT_TIMEOUT_S = 30 * 60
# Картинки (PNG, JPG): предел по числу пикселей — сжатый файл может весить мало,
# а в памяти раскрыться в гигабайты. 80 Мп — с запасом для фото и сканов чертежей.
MAX_IMAGE_MEGAPIXELS = int(os.environ.get("APJ_MAX_IMAGE_MP", 80))

# Распознавание текста на картинках (Apple Vision, локально). APJ_OCR=0 — выключить.
# Языки — в порядке предпочтения, через запятую: APJ_OCR_LANGS=ru-RU,en-US
OCR_ENABLED = os.environ.get("APJ_OCR", "1") != "0"
OCR_LANGUAGES = os.environ.get("APJ_OCR_LANGS", "ru-RU,en-US").split(",")

# Версия обработчика. Если меняется она или версия Docling, сохранённый
# разбор считается устаревшим (это понадобится на этапе 3).
PROCESSOR_VERSION = f"apj-{__version__}+docling-{version('docling')}"
