"""Разделы — небольшие куски документа, которые помощник находит и читает по одному.

Правило нарезки (одинаковое для любых документов):
  - раздел никогда не переходит на другую страницу — ссылка на страницу всегда точная;
  - новый раздел начинается с каждой страницы и с каждого заголовка на ней;
  - слишком длинный кусок делится по границам абзацев; таблица не режется никогда.

Идентификатор строится от физической страницы: doc-001-v1-p0005, следующие куски той же
страницы — doc-001-v1-p0005-2. Страницы файла при повторном разборе не меняются,
поэтому и id остаются прежними.

Разделы строятся из уже сохранённых document.json (PDF) или pages.json + ocr.json (картинки),
без повторного запуска Docling.
"""

import json
import shutil
from pathlib import Path

from apj.ocr import lines_to_markdown
from apj.storage import write_json_atomic

SECTIONS_VERSION = 3  # меняется, если меняется правило нарезки -> разделы строятся заново
MAX_SECTION_CHARS = 6000  # ~1,5 тыс. слов: помещается в ответ поиска целиком
PICTURE_PLACEHOLDER = "[изображение на странице]"  # не считается текстом


def section_id(doc_id: str, version_no: int, page_no: int, part: int) -> str:
    base = f"{doc_id}-v{version_no}-p{page_no:04d}"
    return base if part == 1 else f"{base}-{part}"


# ---------- Markdown одного элемента Docling ----------


def _item_markdown(item, doc) -> str:
    label = str(item.label)
    text = (getattr(item, "text", "") or "").strip()
    if label in ("title", "section_header"):
        return f"## {text}" if text else ""
    if label == "table":
        # таблица целиком: заголовки столбцов, единицы, связь ячеек — как их собрал Docling
        return item.export_to_markdown(doc=doc).strip()
    if label == "picture":
        return PICTURE_PLACEHOLDER
    if label == "list_item":
        marker = (getattr(item, "marker", "") or "-").strip()
        return f"{marker} {text}" if text else ""
    if label == "code":
        return f"```\n{text}\n```" if text else ""
    return text


def _split_blocks(blocks: list[tuple[str, bool]]) -> list[list[str]]:
    """Делит блоки (markdown, это_таблица) на части не длиннее MAX_SECTION_CHARS.

    Режем только между блоками; таблица остаётся целой, даже если она одна длиннее предела.
    """
    parts, current, size = [], [], 0
    for md, _is_table in blocks:
        if current and size + len(md) > MAX_SECTION_CHARS:
            parts.append(current)
            current, size = [], 0
        current.append(md)
        size += len(md) + 2
    if current:
        parts.append(current)
    return parts


# ---------- построение ----------


def _page_header(meta: dict) -> str:
    """Шапка раздела: всё, что нужно, чтобы сослаться на источник, не открывая другие файлы."""
    lines = [
        f"> Раздел `{meta['section_id']}` · документ {meta['doc_id']} v{meta['version']}",
        f"> Физическая страница файла: {meta['page_no']} из {meta['page_count']}"
        + (f" · метка страницы в PDF: {meta['pdf_page_label']}" if meta.get("pdf_page_label") else ""),
    ]
    if meta.get("heading"):
        lines.append(f"> Заголовок: {meta['heading']}")
    elif meta.get("previous_heading"):
        prev = meta["previous_heading"]
        lines.append(f"> Ближайший заголовок выше: «{prev['text']}» (стр. {prev['page_no']})")
    if meta.get("sheet_title_guess"):
        lines.append(f"> Название листа (догадка по правому нижнему углу): {meta['sheet_title_guess']}")
    if meta.get("header_footer_text"):
        lines.append("> Колонтитулы/штамп: " + " · ".join(meta["header_footer_text"]))
    image = f"> Изображение страницы: {meta['image']}"
    if meta.get("tiles"):
        image += f" · увеличенные фрагменты: {', '.join(meta['tiles'])}"
    lines.append(image)
    lines.append(f"> Оригинал: {meta['original_path']}")
    if meta.get("text_source") == "ocr":
        lines.append("> Текст ниже РАСПОЗНАН OCR — возможны ошибки, [неуверенно] — низкая уверенность.")
    elif meta.get("text_source") == "docling_ocr":
        lines.append("> Текст мог быть частично распознан OCR (разбор с --ocr) — возможны ошибки.")
    return "\n".join(lines) + "\n\n"


def build_sections(project_root: Path, doc: dict, ver: dict) -> list[dict]:
    """Строит разделы одной версии документа и записывает sections/ и sections.json рядом с pages.json.

    Возвращает список описаний разделов (без текста).
    """
    outputs = ver["processing"]["outputs"]
    pages_path = project_root / outputs["pages"]
    out_dir = pages_path.parent
    pages_info = json.loads(pages_path.read_text(encoding="utf-8"))
    pages = {p["page_no"]: p for p in pages_info["pages"]}

    # блоки по страницам: {page_no: [[heading, previous_heading, [(md, is_table), ...]], ...]}
    # heading — только если кусок начинается с заголовка; иначе previous_heading — ближайший выше.
    chunks: dict[int, list[list]] = {n: [] for n in pages}
    if outputs.get("docling_json"):
        from docling_core.types.doc.document import DoclingDocument

        docling = DoclingDocument.load_from_json(project_root / outputs["docling_json"])
        last_heading = None
        for item, _level in docling.iterate_items():
            prov = getattr(item, "prov", None)
            if not prov:
                continue
            page_no = prov[0].page_no
            md = _item_markdown(item, docling)
            if not md or page_no not in chunks:
                continue
            is_heading = str(item.label) in ("title", "section_header")
            page_chunks = chunks[page_no]
            # новый раздел: первая запись на странице или заголовок
            if is_heading:
                page_chunks.append([item.text.strip(), None, []])
                last_heading = {"text": item.text.strip(), "page_no": page_no}
            elif not page_chunks:
                page_chunks.append([None, last_heading, []])
            page_chunks[-1][2].append((md, str(item.label) == "table"))

        # Текст страниц без текстового слоя, распознанный OCR, — в конец раздела страницы
        ocr_path = pages_path.parent / "ocr.json"
        if ocr_path.is_file():
            ocr_data = json.loads(ocr_path.read_text(encoding="utf-8"))
            for page_no_str, lines in ocr_data.get("pages_lines", {}).items():
                page_no, text = int(page_no_str), lines_to_markdown(lines)
                if not text or page_no not in chunks:
                    continue
                if not chunks[page_no]:
                    chunks[page_no].append([None, None, []])
                chunks[page_no][-1][2].append((text, False))
    else:  # картинка: распознанный текст (если был) — один блок
        body = _strip_comment((project_root / pages[1]["markdown"]).read_text(encoding="utf-8"))
        if body.strip():
            chunks[1].append([None, None, [(body.strip(), False)]])

    sections_dir = out_dir / "sections"
    if sections_dir.exists():
        shutil.rmtree(sections_dir)  # сгенерированное программой; правок человека здесь нет
    sections_dir.mkdir(parents=True)
    rel = lambda p: p.relative_to(project_root).as_posix()  # noqa: E731

    result = []
    for page_no, page in sorted(pages.items()):
        # на странице без текста — один раздел-указатель на изображение
        groups = [
            (heading, previous, part)
            for heading, previous, blocks in chunks[page_no]
            for part in _split_blocks(blocks)
        ] or [(None, None, [])]
        for part_no, (heading, previous, mds) in enumerate(groups, start=1):
            sid = section_id(doc["doc_id"], ver["version"], page_no, part_no)
            meta = {
                "section_id": sid,
                "doc_id": doc["doc_id"],
                "version": ver["version"],
                "page_no": page_no,
                "page_count": pages_info["page_count"],
                "pdf_page_label": page.get("pdf_page_label"),
                "printed_page_number": page.get("printed_page_number"),  # не выдумываем: null
                "heading": heading,
                "previous_heading": previous,
                "sheet_title_guess": page.get("sheet_title_guess"),
                "header_footer_text": page.get("header_footer_text", []),
                "image": page["image"],
                "tiles": [t["image"] for t in page.get("tiles", [])],
                "original_path": ver["original_path"],
                "text_source": page.get("text_source") or ("pdf_text" if mds else None),
            }
            body = "\n\n".join(mds)
            if not body:
                body = "Текста нет — содержание только на изображении (см. «Изображение страницы» выше)."
            path = sections_dir / f"{sid}.md"
            path.write_text(_page_header(meta) + body + "\n", encoding="utf-8")
            # знаки только настоящего текста: заглушки картинок не в счёт
            text_only = "\n\n".join(md for md in mds if md != PICTURE_PLACEHOLDER)
            meta.update(path=rel(path), chars=len(text_only))
            result.append(meta)

    write_json_atomic(
        out_dir / "sections.json",
        {
            "sections_version": SECTIONS_VERSION,
            "doc_id": doc["doc_id"],
            "version": ver["version"],
            "sections": result,
        },
    )
    return result


def load_sections(project_root: Path, ver: dict) -> list[dict] | None:
    """Разделы версии, если они построены текущим правилом нарезки; иначе None."""
    path = project_root / Path(ver["processing"]["outputs"]["pages"]).parent / "sections.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("sections_version") != SECTIONS_VERSION:
        return None
    return data["sections"]


def _strip_comment(markdown: str) -> str:
    if markdown.startswith("<!--"):
        return markdown.split("-->", 1)[1]
    return markdown
