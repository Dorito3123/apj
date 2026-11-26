"""Хранение: папки проектов, оригиналы, хеши, manifest.json и контекст проекта.

Этот модуль ничего не знает о Docling — он только раскладывает файлы
и ведёт учёт. Два служебных файла разделены намеренно:
  manifest.json — документы и результаты обработки (переписывает программа);
  context.json  — контекст проекта, который ввёл человек (обработка его не трогает).

В manifest.json есть и подписи человека (название, назначение, статус, заметка,
выбор актуальной версии). Чтобы их не затёр разбор, который идёт параллельно,
любое изменение делается через update_manifest: под блокировкой файла
перечитать -> поменять только своё -> сохранить.
"""

import fcntl
import hashlib
import json
import os
import re
import shutil
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from apj.config import projects_dir

MANIFEST_SCHEMA_VERSION = 1
PROJECT_SUBDIRS = ("originals", "prepared", "assets")

# Статус версии документа — подпись человека.
# Это не то же самое, что выбор актуальной версии (current_version): статус описывает,
# чем документ является, а current_version — какую версию брать по умолчанию.
STATUS_LABELS = {
    "current": "актуальная версия",
    "draft": "черновик",
    "reference": "референс",
}

# Поля контекста проекта: (ключ, подпись). Любое поле можно оставить пустым.
CONTEXT_FIELDS = (
    ("title", "Название"),
    ("description", "Описание"),
    ("goal", "Цель"),
    ("stage", "Стадия"),
    ("audience", "Аудитория"),
    ("constraints", "Ограничения"),
    ("deadlines", "Известные сроки"),
    ("budget", "Бюджет"),
    ("open_questions", "Открытые вопросы"),
)

_TRANSLIT = dict(
    zip(
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
        "a b v g d e e zh z i y k l m n o p r s t u f kh ts ch sh shch _ y _ e yu ya".split(),
    )
)
_TRANSLIT["ъ"] = _TRANSLIT["ь"] = ""


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json_atomic(path: Path, data) -> None:
    """Пишем во временный файл и подменяем: при сбое старый файл останется целым."""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def safe_filename(name: str) -> str:
    """Имя файла без символов, которые мешают в путях. Кириллица сохраняется."""
    stem, suffix = os.path.splitext(name)
    stem = re.sub(r"[^\w\-. ]+", "_", stem).strip(" ._") or "document"
    return f"{stem[:80]}{suffix.lower()}"


def slugify(title: str) -> str:
    """«Отель Чилюскинцев» -> «otel-chilyuskintsev» — имя папки проекта."""
    out = "".join(_TRANSLIT.get(ch, ch) if ch in _TRANSLIT else ch for ch in title.lower())
    out = re.sub(r"[^a-z0-9]+", "-", out.replace("-", " ")).strip("-")
    return out[:50].strip("-") or "project"


def list_projects(base: Path | None = None) -> list["Project"]:
    base = base or projects_dir()
    if not base.is_dir():
        return []
    return sorted(
        (Project(p) for p in base.iterdir() if (p / "manifest.json").is_file()),
        key=lambda pr: pr.root.name,
    )


class Project:
    """Одна папка пользовательского проекта."""

    def __init__(self, root: Path):
        self.root = root

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @property
    def context_path(self) -> Path:
        return self.root / "context.json"

    @property
    def slug(self) -> str:
        return self.root.name

    @classmethod
    def create(cls, slug: str, title: str = "", base: Path | None = None) -> "Project":
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", slug):
            raise ValueError(
                "Короткое имя проекта: латиница в нижнем регистре, цифры, '-' или '_'"
            )
        root = (base or projects_dir()) / slug
        if (root / "manifest.json").exists():
            raise FileExistsError(f"Проект уже существует: {root}")
        for sub in PROJECT_SUBDIRS:
            (root / sub).mkdir(parents=True, exist_ok=True)
        project = cls(root)
        write_json_atomic(
            project.manifest_path,
            {
                "schema_version": MANIFEST_SCHEMA_VERSION,
                "project_id": slug,
                "title": title or slug,
                "created_at": now_iso(),
                "documents": [],
            },
        )
        project.save_context({"title": title or slug})
        return project

    @classmethod
    def open(cls, slug_or_path: str, base: Path | None = None) -> "Project":
        path = Path(slug_or_path).expanduser()
        root = path if path.is_absolute() or path.exists() else (base or projects_dir()) / slug_or_path
        if not (root / "manifest.json").exists():
            raise FileNotFoundError(f"Проект не найден: {root}")
        return cls(root.resolve())  # «.» -> полный путь: нужен для имени проекта

    # --- manifest ---

    def load_manifest(self) -> dict:
        return json.loads(self.manifest_path.read_text(encoding="utf-8"))

    def save_manifest(self, manifest: dict) -> None:
        write_json_atomic(self.manifest_path, manifest)

    @contextmanager
    def _locked(self):
        """Блокировка manifest.json: терминал и браузер не пишут его одновременно."""
        (self.root / ".apj").mkdir(exist_ok=True)  # служебная папка программы
        with (self.root / ".apj" / "manifest.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def update_manifest(self, change):
        """Перечитывает manifest, применяет change(manifest), сохраняет. Возвращает результат change."""
        with self._locked():
            manifest = self.load_manifest()
            result = change(manifest)
            self.save_manifest(manifest)
            return result

    def find_by_hash(self, manifest: dict, sha256: str):
        for doc in manifest["documents"]:
            for ver in doc["versions"]:
                if ver["sha256"] == sha256:
                    return doc, ver
        return None, None

    @staticmethod
    def find_doc(manifest: dict, doc_id: str) -> dict:
        for doc in manifest["documents"]:
            if doc["doc_id"] == doc_id:
                return doc
        raise ValueError(f"Нет документа {doc_id}")

    @classmethod
    def find_version(cls, manifest: dict, doc_id: str, version_no: int) -> tuple[dict, dict]:
        doc = cls.find_doc(manifest, doc_id)
        for ver in doc["versions"]:
            if ver["version"] == version_no:
                return doc, ver
        raise ValueError(f"Нет версии {doc_id} v{version_no}")

    # --- подписи человека: меняются без повторного разбора ---

    def edit_document(
        self,
        doc_id: str,
        *,
        title: str | None = None,
        purpose: str | None = None,
        current_version: int | None = None,
    ) -> dict:
        """Меняет название, назначение или выбор актуальной версии. None — не трогать."""

        def change(manifest):
            doc = self.find_doc(manifest, doc_id)
            if title is not None:
                if not title.strip():
                    raise ValueError("Название документа не может быть пустым.")
                doc["title"] = title.strip()
            if purpose is not None:
                doc["purpose"] = purpose.strip()
            if current_version is not None:
                self.find_version(manifest, doc_id, current_version)  # такая версия есть?
                doc["current_version"] = current_version
            doc["edited_at"] = now_iso()
            return doc

        return self.update_manifest(change)

    def edit_version(
        self,
        doc_id: str,
        version_no: int,
        *,
        status: str | None = None,
        note: str | None = None,
    ) -> dict:
        """Меняет статус или заметку «что изменилось» у одной версии. None — не трогать."""
        if status is not None and status not in STATUS_LABELS:
            raise ValueError(f"Неизвестный статус: {status}")

        def change(manifest):
            _doc, ver = self.find_version(manifest, doc_id, version_no)
            if status is not None:
                ver["status"] = status
            if note is not None:
                ver["note"] = note.strip()
            ver["edited_at"] = now_iso()
            return ver

        return self.update_manifest(change)

    def set_processing(self, doc_id: str, version_no: int, processing: dict) -> tuple[dict, dict]:
        """Записывает результат разбора. Подписи человека при этом не трогаются."""

        def change(manifest):
            doc, ver = self.find_version(manifest, doc_id, version_no)
            ver["processing"] = processing
            return doc, ver

        return self.update_manifest(change)

    # --- контекст проекта (вводит человек) ---

    def load_context(self) -> dict:
        context = {key: "" for key, _label in CONTEXT_FIELDS}
        if self.context_path.exists():
            context.update(json.loads(self.context_path.read_text(encoding="utf-8")))
        elif not context["title"]:
            context["title"] = self.load_manifest().get("title", self.slug)
        return context

    def save_context(self, context: dict) -> None:
        data = {key: (context.get(key) or "").strip() for key, _label in CONTEXT_FIELDS}
        data["updated_at"] = now_iso()
        write_json_atomic(self.context_path, data)

    # --- добавление оригинала ---

    def add_original(
        self,
        src: Path,
        sha256: str,
        title: str,
        purpose: str,
        status: str,
        original_name: str | None = None,
        version_of: str | None = None,
        note: str = "",
        make_current: bool = False,
    ) -> tuple[dict, dict]:
        """Копирует оригинал и регистрирует его в manifest.

        version_of=None — новый документ (doc-NNN, версия 1, она же актуальная).
        version_of="doc-001" — следующая версия этого документа. Актуальной она становится,
        только если make_current=True: выбор актуальной версии — решение человека.
        """
        name = original_name or src.name

        def change(manifest):
            if version_of is None:
                numbers = [int(d["doc_id"].split("-")[1]) for d in manifest["documents"]]
                doc = {
                    "doc_id": f"doc-{max(numbers, default=0) + 1:03d}",
                    "title": title or Path(name).stem,
                    "purpose": purpose,
                    "current_version": 1,
                    "versions": [],
                }
                manifest["documents"].append(doc)
                version_no = 1
            else:
                doc = self.find_doc(manifest, version_of)
                version_no = max(v["version"] for v in doc["versions"]) + 1
                if make_current:
                    doc["current_version"] = version_no

            dest = self.root / "originals" / doc["doc_id"] / f"v{version_no}__{safe_filename(name)}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)  # копия байт в байт; оригинал не изменяется
            version = {
                "version": version_no,
                "status": status,
                "note": note.strip(),
                "sha256": sha256,
                "original_filename": name,
                "original_path": self.rel(dest),
                "size_bytes": dest.stat().st_size,
                "added_at": now_iso(),
                "processing": {"state": "pending"},
            }
            doc["versions"].append(version)
            return doc, version

        return self.update_manifest(change)

    def prepared_dir(self, doc_id: str, version_no: int) -> Path:
        return self.root / "prepared" / doc_id / f"v{version_no}"

    def rel(self, path: Path) -> str:
        """Путь относительно корня проекта — так папку можно переносить."""
        return path.relative_to(self.root).as_posix()
