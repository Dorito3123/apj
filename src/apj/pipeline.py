"""Сценарий «добавить документ и подготовить» — общий для терминала и браузера.

Связывает хранение (storage.py) и разбор (processing.py):
  хеш файла -> уже есть? -> проверка -> копия оригинала -> разбор -> запись в manifest.json

Разбор идёт долго, а manifest за это время может поменять человек (в браузере или терминале).
Поэтому результат разбора записывается отдельным шагом Project.set_processing —
только в поле processing своей версии, поверх свежепрочитанного manifest.
"""

from dataclasses import dataclass
from pathlib import Path

from apj.assistant_folder import build_assistant_folder
from apj.config import PROCESSOR_VERSION
from apj.processing import FileCheckError, check_file, file_kind, process_file
from apj.storage import STATUS_LABELS, Project, sha256_of

__all__ = ["STATUS_LABELS", "AddResult", "add_document", "refresh_assistant_folder", "reprocess"]


def refresh_assistant_folder(project: Project, progress=None) -> list[str]:
    """Пересобирает INDEX.md и др. после любых изменений. Сбой не отменяет сделанного — только предупреждение."""
    report = progress or (lambda _msg: None)
    try:
        warnings = build_assistant_folder(project).warnings
    except Exception as e:
        warnings = [f"Папка для помощника не обновлена: {type(e).__name__}: {e}"]
    for w in warnings:
        report(f"Предупреждение: {w}")
    return warnings


@dataclass
class AddResult:
    outcome: str  # "processed" | "reused" | "failed" | "rejected"
    message: str
    doc: dict | None = None
    version: dict | None = None

    @property
    def ok(self) -> bool:
        return self.outcome in ("processed", "reused")


def add_document(
    project: Project,
    src: Path,
    title: str = "",
    purpose: str = "",
    status: str = "current",
    ocr: bool = False,
    original_name: str | None = None,
    progress=None,
    version_of: str | None = None,
    note: str = "",
    make_current: bool = False,
) -> AddResult:
    """Добавляет файл (PDF, PNG, JPG) в проект и разбирает его.

    original_name — настоящее имя файла, если src — временная копия (загрузка из браузера).
    version_of — doc_id, если это новая версия уже добавленного документа;
    make_current — сразу выбрать эту версию актуальной.
    """
    if status not in STATUS_LABELS:
        raise ValueError(f"Неизвестный статус: {status}")
    try:
        file_kind(original_name or src.name)
    except FileCheckError as e:
        return AddResult("rejected", str(e))
    report = progress or (lambda _msg: None)
    manifest = project.load_manifest()
    if version_of is not None:
        project.find_doc(manifest, version_of)  # ValueError, если такого документа нет
    sha = sha256_of(src)
    doc, ver = project.find_by_hash(manifest, sha)

    if ver is not None:
        # Идентичный файл уже есть (возможно, под другим документом) — вторую копию не делаем,
        # подписи человека не трогаем.
        where = f"{doc['doc_id']} v{ver['version']} «{doc['title']}»"
        p = ver["processing"]
        prev_ocr = p.get("ocr") if isinstance(p.get("ocr"), dict) else {}
        wants_more_ocr = ocr and not prev_ocr.get("docling_ocr")  # попросили OCR, а прошлый разбор без него
        if p["state"] == "done" and p.get("processor_version") == PROCESSOR_VERSION and not wants_more_ocr:
            return AddResult(
                "reused",
                f"Такой файл уже есть в проекте: {where}. Использован сохранённый разбор.",
                doc,
                ver,
            )
        # Разбор не удался, сделан другой версией обработчика или без запрошенного OCR:
        # разбираем сохранённый оригинал заново.
        report(f"Такой файл уже есть в проекте ({where}), разбираю заново…")
        return _process(project, doc, ver, ocr, progress)

    # Проверяем ДО копирования: отклонённый файл не должен оседать в проекте.
    try:
        check_file(src, original_name)
    except FileCheckError as e:
        return AddResult("rejected", str(e))

    doc, ver = project.add_original(
        src,
        sha,
        title,
        purpose,
        status,
        original_name=original_name,
        version_of=version_of,
        note=note,
        make_current=make_current,
    )
    report(f"Оригинал сохранён: {ver['original_path']} ({doc['doc_id']} v{ver['version']})")
    return _process(project, doc, ver, ocr, progress)


def reprocess(project: Project, doc_id: str, version_no: int, ocr: bool = False, progress=None) -> AddResult:
    """Разбирает сохранённый оригинал заново (например, после ошибки или с OCR)."""
    doc, ver = project.find_version(project.load_manifest(), doc_id, version_no)
    return _process(project, doc, ver, ocr, progress)


def _process(project: Project, doc: dict, ver: dict, ocr: bool, progress) -> AddResult:
    out_dir = project.prepared_dir(doc["doc_id"], ver["version"])
    # разделы прежнего разбора устарели — их пересоберёт refresh_assistant_folder
    (out_dir / "sections.json").unlink(missing_ok=True)
    assets_dir = project.root / "assets" / doc["doc_id"] / f"v{ver['version']}"
    source_ref = {
        "doc_id": doc["doc_id"],
        "version": ver["version"],
        "original_path": ver["original_path"],
    }
    processing = process_file(
        project.root / ver["original_path"],
        project.root,
        out_dir,
        assets_dir,
        source_ref,
        ocr=ocr,
        progress=progress,
    )
    if processing["state"] == "done":
        processing["outputs"] = {
            # у картинок разбора Docling нет — null, а не несуществующий путь
            "docling_json": project.rel(out_dir / "document.json")
            if processing.get("kind") == "pdf"
            else None,
            "markdown": project.rel(out_dir / "document.md"),
            "pages": project.rel(out_dir / "pages.json"),
            "assets": project.rel(assets_dir),
            # строки, распознанные OCR, с уверенностью и координатами (только у картинок)
            "ocr": project.rel(out_dir / "ocr.json") if (out_dir / "ocr.json").is_file() else None,
        }
    # doc и ver прочитаны до разбора; берём свежие — с правками, сделанными за время разбора.
    doc, ver = project.set_processing(doc["doc_id"], ver["version"], processing)
    refresh_assistant_folder(project, progress)

    if processing["state"] != "done":
        return AddResult("failed", processing["error"], doc, ver)
    ocr = processing.get("ocr") if isinstance(processing.get("ocr"), dict) else {}
    if processing.get("kind") == "image":
        what = f"картинка {processing['width_px']}×{processing['height_px']} px"
        what += f", строк текста (OCR): {ocr['lines']}" if ocr.get("state") == "done" else ""
    else:
        what = f"страниц {processing['page_count']}, таблиц {processing['tables']}, изображений {processing['images']}"
        what += f", OCR страниц без текста: {ocr['pages']}" if ocr.get("state") == "done" else ""
    return AddResult("processed", f"Готово за {processing['duration_s']} с: {what}.", doc, ver)
