"""Обработка файлов: проверка, разбор, сохранение результатов.

Поддерживаются PDF (разбор через Docling) и картинки PNG/JPG (скриншоты, фото, референсы).
Картинка — это «документ из одной страницы» без текстового слоя: сохраняем изображение
для просмотра и те же pages.json/document.md, что у PDF. Текст с картинки распознаётся
локально (ocr.py, Apple Vision) и помечается как распознанный, а не как точный текст.

Путь данных одного файла:
  оригинал PDF
    -> проверка (открывается ли, не защищён ли, сколько страниц)
    -> Docling: структура документа (заголовки, абзацы, таблицы + номера страниц)
    -> document.json  (полный структурированный результат Docling, с источниками)
    -> document.md    (читаемый Markdown всего документа)
    -> pages/page-NNNN.md + pages.json (текст по физическим страницам для сверки)
    -> assets/.../page-NNNN.png + фрагменты (изображения страниц для схем)
"""

import time
from collections import Counter
from pathlib import Path

import pypdfium2 as pdfium

from PIL import Image, UnidentifiedImageError

from apj.config import (
    DOCUMENT_TIMEOUT_S,
    MAX_FILE_SIZE_MB,
    MAX_IMAGE_MEGAPIXELS,
    MAX_PAGES,
    OCR_LANGUAGES,
    PROCESSOR_VERSION,
)
from apj.ocr import ENGINE as OCR_ENGINE
from apj.ocr import OcrUnavailable, lines_to_markdown, recognize_regions
from apj.page_images import (
    image_regions_for_ocr,
    iter_pages_for_ocr,
    open_upright,
    render_image_file,
    render_page_images,
)
from apj.storage import now_iso, write_json_atomic

# Расширение -> вид файла. Вид определяет, каким путём идёт разбор.
SUPPORTED_SUFFIXES = {".pdf": "pdf", ".png": "image", ".jpg": "image", ".jpeg": "image"}
IMAGE_FORMATS = {"PNG", "JPEG"}  # что реально внутри файла, по данным Pillow


class FileCheckError(Exception):
    """Понятная пользователю причина, по которой файл нельзя обработать."""


def file_kind(name: str) -> str:
    """'pdf' или 'image' по расширению имени файла."""
    kind = SUPPORTED_SUFFIXES.get(Path(name).suffix.lower())
    if kind is None:
        raise FileCheckError(
            f"Формат «{Path(name).suffix or 'без расширения'}» не поддерживается. "
            "Можно загрузить PDF, PNG или JPG."
        )
    return kind


def check_file(path: Path, name: str | None = None) -> dict:
    """Проверка до копирования. name — настоящее имя файла, если path — временная копия."""
    if file_kind(name or path.name) == "image":
        return check_image(path)
    return check_pdf(path)


def _check_size(path: Path) -> None:
    size_mb = path.stat().st_size / (1024 * 1024)
    if size_mb > MAX_FILE_SIZE_MB:
        raise FileCheckError(f"Файл {size_mb:.1f} МБ больше предела {MAX_FILE_SIZE_MB} МБ.")
    if path.stat().st_size == 0:
        raise FileCheckError("Файл пустой (0 байт).")


def check_image(path: Path) -> dict:
    _check_size(path)
    try:
        with Image.open(path) as image:  # читает только заголовок, не всю картинку
            fmt, (w, h) = image.format, image.size
            if w * h > MAX_IMAGE_MEGAPIXELS * 1_000_000:
                raise FileCheckError(
                    f"Картинка {w}×{h} px ({w * h / 1e6:.0f} Мп) больше предела "
                    f"{MAX_IMAGE_MEGAPIXELS} Мп. Уменьшите её и загрузите снова."
                )
            image.verify()  # проверка целостности без раскрытия в память
    except (UnidentifiedImageError, OSError, SyntaxError) as e:
        raise FileCheckError(f"Файл не открывается как картинка (возможно, повреждён): {e}") from e
    except Image.DecompressionBombError as e:
        raise FileCheckError(f"Картинка слишком большая по числу пикселей: {e}") from e
    if fmt not in IMAGE_FORMATS:
        raise FileCheckError(f"Внутри файла формат {fmt}, а не PNG/JPG. Сохраните его как PNG или JPG.")
    return {"page_count": 1, "page_labels": [None], "format": fmt, "width_px": w, "height_px": h}


def check_pdf(path: Path) -> dict:
    """Быстрая проверка до запуска тяжёлого разбора.

    Возвращает число страниц и метки страниц, заданные внутри PDF (если есть).
    """
    _check_size(path)
    try:
        pdf = pdfium.PdfDocument(str(path))
    except pdfium.PdfiumError as e:
        text = str(e).lower()
        if "password" in text:
            raise FileCheckError("PDF защищён паролем. Снимите защиту и загрузите снова.") from e
        raise FileCheckError(f"Файл не открывается как PDF (возможно, повреждён): {e}") from e
    try:
        page_count = len(pdf)
        if page_count == 0:
            raise FileCheckError("В PDF нет ни одной страницы.")
        if page_count > MAX_PAGES:
            raise FileCheckError(
                f"В PDF {page_count} страниц, предел — {MAX_PAGES}. Разделите файл на части."
            )
        # Метка страницы — это номер, который автор PDF задал сам (например «iv» или «А-5»).
        # Если меток нет, pdfium возвращает пустую строку — тогда пишем None, а не выдумываем.
        labels = [pdf.get_page_label(i) or None for i in range(page_count)]
    finally:
        pdf.close()
    return {"page_count": page_count, "page_labels": labels}


def _ranges(nums: list[int]) -> str:
    """[1, 2, 3, 7] -> "1–3, 7" — чтобы длинные списки страниц читались."""
    parts, start = [], None
    for i, n in enumerate(nums):
        if start is None:
            start = n
        if i + 1 == len(nums) or nums[i + 1] != n + 1:
            parts.append(str(start) if start == n else f"{start}–{n}")
            start = None
    return ", ".join(parts)


def _make_converter(ocr: bool):
    # Импорт внутри функции: Docling загружается несколько секунд,
    # и остальным командам он не нужен.
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import OcrMacOptions, PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions(
        # OCR внутри Docling (--ocr) — для сканов текста: восстанавливает заголовки и таблицы.
        # Движок — Apple Vision, как и у картинок: без сети и скачивания моделей.
        do_ocr=ocr,
        ocr_options=OcrMacOptions(lang=OCR_LANGUAGES),
        do_table_structure=True,  # восстанавливать строки/столбцы таблиц
        document_timeout=DOCUMENT_TIMEOUT_S,
        generate_page_images=False,  # картинки страниц рендерим сами (page_images.py)
    )
    return DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )


# Где искать название листа: правый нижний угол (там обычно штамп чертежа).
# Это догадка по положению, а не надёжный факт — так и помечается в pages.json.
CORNER_MIN_X = 0.75  # левая граница текста правее 75% ширины
CORNER_MAX_Y = 0.12  # верхняя граница текста в нижних 12% высоты


def process_pdf(
    pdf_path: Path,
    project_root: Path,
    out_dir: Path,
    assets_dir: Path,
    source_ref: dict,
    ocr: bool = False,
    progress=None,
) -> dict:
    """Разбирает один PDF: текст и структура в out_dir, изображения страниц в assets_dir.

    source_ref — сведения об источнике (doc_id, version, путь к оригиналу),
    которые пишутся в шапку каждого файла страницы.
    progress — необязательная функция progress("текст"), чтобы показывать этапы
    (в терминале или в браузере).
    Возвращает словарь для записи в manifest.json. Исключения не выбрасывает:
    ошибка записывается в результат с понятным текстом.
    """
    report = progress or (lambda _msg: None)
    started = time.monotonic()
    result = {"state": "error", "processor_version": PROCESSOR_VERSION, "started_at": now_iso()}
    try:
        report("Проверка файла…")
        info = check_pdf(pdf_path)
        report(f"Разбор структуры (Docling), страниц: {info['page_count']}…")
        from docling.datamodel.base_models import ConversionStatus

        conv = _make_converter(ocr).convert(
            pdf_path,
            raises_on_error=False,
            max_num_pages=MAX_PAGES,
            max_file_size=MAX_FILE_SIZE_MB * 1024 * 1024,
        )
        if conv.status not in (ConversionStatus.SUCCESS, ConversionStatus.PARTIAL_SUCCESS):
            details = "; ".join(e.error_message for e in conv.errors) or str(conv.status)
            raise FileCheckError(f"Docling не смог разобрать файл: {details}")

        doc = conv.document
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "pages").mkdir(exist_ok=True)

        # 1. Полный структурированный результат Docling (с координатами и страницами).
        doc.save_as_json(out_dir / "document.json", ensure_ascii=False)
        # 2. Markdown всего документа.
        (out_dir / "document.md").write_text(doc.export_to_markdown(), encoding="utf-8")

        # 3. Разбивка по физическим страницам файла.
        # Колонтитулы (шапки, штампы с номером листа) Docling относит к слою
        # FURNITURE. В общий document.md они не идут, а в постраничные файлы — идут,
        # чтобы при сверке был виден напечатанный номер листа.
        from docling_core.types.doc.document import ContentLayer

        all_layers = {ContentLayer.BODY, ContentLayer.FURNITURE}
        items_per_page: Counter = Counter()
        tables_per_page: Counter = Counter()
        pictures_per_page: Counter = Counter()
        furniture_per_page: dict[int, list[str]] = {}
        corner_text_per_page: dict[int, list[str]] = {}
        for item, _level in doc.iterate_items(included_content_layers=all_layers):
            for prov in getattr(item, "prov", []) or []:
                text = getattr(item, "text", "")
                size = doc.pages[prov.page_no].size
                box = prov.bbox.to_bottom_left_origin(size.height)
                if text and box.l / size.width > CORNER_MIN_X and box.t / size.height < CORNER_MAX_Y:
                    corner_text_per_page.setdefault(prov.page_no, []).append(text)
                if item.content_layer == ContentLayer.FURNITURE:
                    if text:
                        furniture_per_page.setdefault(prov.page_no, []).append(text)
                    continue
                items_per_page[prov.page_no] += 1
                if item.label == "table":
                    tables_per_page[prov.page_no] += 1
                elif item.label == "picture":
                    pictures_per_page[prov.page_no] += 1

        # 4. Изображения страниц: обзор + увеличенные фрагменты крупных листов.
        report("Изображения страниц…")
        images = render_page_images(pdf_path, assets_dir, project_root)

        text_chars = {
            n: len(doc.export_to_markdown(page_no=n, image_placeholder="").strip())
            for n in range(1, info["page_count"] + 1)
        }
        # 5. Распознавание текста на страницах без текстового слоя (сканы, визуализации,
        # чертежи с текстом-кривыми). Сбой OCR не ломает разбор — только предупреждение.
        textless = [n for n, chars in text_chars.items() if chars == 0]
        ocr_pages, ocr_info = _ocr_pdf_pages(pdf_path, textless, out_dir, source_ref, report)

        pages = []
        for page_no in range(1, info["page_count"] + 1):
            label = info["page_labels"][page_no - 1]
            md = doc.export_to_markdown(page_no=page_no, included_content_layers=all_layers)
            page_file = out_dir / "pages" / f"page-{page_no:04d}.md"
            header = (
                f"<!-- источник: {source_ref['doc_id']} v{source_ref['version']}, "
                f"файл {source_ref['original_path']}, "
                f"физическая страница PDF {page_no} из {info['page_count']}, "
                f"метка страницы в PDF: {label if label else 'не задана'}. "
                f"Изображение страницы: {images[page_no]['image']}"
                + (
                    f"; увеличенные фрагменты ({len(images[page_no]['tiles'])}): "
                    + ", ".join(t["image"] for t in images[page_no]["tiles"])
                    if images[page_no]["tiles"]
                    else ""
                )
                + " -->\n\n"
            )
            ocr_text = lines_to_markdown(ocr_pages.get(page_no, []))
            if ocr_text:
                md = (md.rstrip() + "\n\n" if md.strip() else "") + (
                    "## Распознанный текст (OCR — возможны ошибки)\n\n" + ocr_text + "\n"
                )
            page_file.write_text(header + md, encoding="utf-8")
            size = doc.pages[page_no].size if page_no in doc.pages else None
            pages.append(
                {
                    "page_no": page_no,  # физический номер страницы в файле, с 1
                    "pdf_page_label": label,  # метка из PDF или null
                    # Напечатанный на листе номер (штамп чертежа и т.п.) автоматически
                    # не определяется — поле заполнится только при надёжном источнике.
                    # Текст колонтитулов сохраняем как есть: номер можно найти там глазами.
                    "printed_page_number": None,
                    "header_footer_text": furniture_per_page.get(page_no, []),
                    "width_pt": round(size.width, 1) if size else None,
                    "height_pt": round(size.height, 1) if size else None,
                    "items": items_per_page.get(page_no, 0),
                    "tables": tables_per_page.get(page_no, 0),
                    "pictures": pictures_per_page.get(page_no, 0),
                    # Только текст основного содержания: без колонтитулов и без
                    # заглушек «<!-- image -->» на месте картинок.
                    "text_chars": text_chars[page_no],
                    # Откуда текст: из текстового слоя PDF или распознан OCR (тогда возможны ошибки)
                    # при --ocr Docling мог распознать часть текста сам — помечаем честно
                    "text_source": ("docling_ocr" if ocr else "pdf_text")
                    if text_chars[page_no]
                    else ("ocr" if ocr_text else None),
                    "ocr_chars": len(ocr_text),
                    # Текст из правого нижнего угла: на чертежах там обычно название листа.
                    # Только догадка по положению; null — если там ничего нет.
                    "sheet_title_guess": " ".join(corner_text_per_page.get(page_no, [])) or None,
                    "markdown": page_file.relative_to(project_root).as_posix(),
                    "image": images[page_no]["image"],
                    "tiles_grid": images[page_no]["grid"],  # [рядов, столбцов]
                    "tiles": images[page_no]["tiles"],
                }
            )

        write_json_atomic(
            out_dir / "pages.json",
            {"source": source_ref, "page_count": info["page_count"], "pages": pages},
        )

        warnings = []
        if conv.status == ConversionStatus.PARTIAL_SUCCESS:
            warnings.append("Docling обработал файл частично: " + "; ".join(e.error_message for e in conv.errors))
        if textless:
            recognized = [n for n in textless if ocr_pages.get(n)]
            still_empty = [n for n in textless if not ocr_pages.get(n)]
            msg = f"Страницы без текстового слоя ({len(textless)}): {_ranges(textless)}."
            if recognized:
                msg += f" Текст распознан OCR (возможны ошибки): {_ranges(recognized)}."
            if still_empty:
                msg += f" Текста не найдено, содержание только на изображении: {_ranges(still_empty)}."
            warnings.append(msg)
            if ocr_info["state"] in ("skipped", "error"):
                warnings.append(f"Распознавание текста не выполнено: {ocr_info.get('reason')}.")
        if not ocr and recognized_share(text_chars, ocr_pages) > 0.5:
            warnings.append(
                "Похоже на скан: большая часть текста получена OCR построчно, без заголовков и таблиц. "
                "Если в скане есть таблицы, можно попробовать OCR внутри Docling (apj add … --ocr): "
                "он восстанавливает структуру, но склеивает строки и чаще ошибается в символах."
            )

        result.update(
            state="done",
            kind="pdf",
            page_count=info["page_count"],
            tables=sum(tables_per_page.values()),
            images=sum(1 + len(i["tiles"]) for i in images.values()),
            ocr={**ocr_info, "docling_ocr": ocr},
            warnings=warnings,
        )
    except FileCheckError as e:
        result["error"] = str(e)
    except Exception as e:  # неожиданная ошибка — сохраняем тип, чтобы было что искать
        result["error"] = f"Непредвиденная ошибка {type(e).__name__}: {e}"
    result["finished_at"] = now_iso()
    result["duration_s"] = round(time.monotonic() - started, 1)
    return result


def recognized_share(text_chars: dict[int, int], ocr_pages: dict[int, list]) -> float:
    """Доля страниц, текст которых получен только OCR."""
    return sum(1 for n in text_chars if ocr_pages.get(n)) / max(1, len(text_chars))


def _ocr_pdf_pages(pdf_path: Path, page_numbers: list[int], out_dir: Path, source_ref: dict, report):
    """OCR указанных страниц. Возвращает ({страница: строки}, сведения для manifest)."""
    info = {"engine": OCR_ENGINE, "state": "skipped", "pages": 0, "lines": 0}
    (out_dir / "ocr.json").unlink(missing_ok=True)
    if not page_numbers:
        info["reason"] = "у всех страниц есть текстовый слой"
        return {}, info
    report(f"Распознавание текста на страницах без текстового слоя: {len(page_numbers)}…")
    result: dict[int, list] = {}
    try:
        for page_no, parts in iter_pages_for_ocr(pdf_path, page_numbers):
            result[page_no] = recognize_regions(parts)
    except OcrUnavailable as e:
        info["reason"] = str(e)
        return {}, info
    except Exception as e:
        info.update(state="error", reason=f"{type(e).__name__}: {e}")
        return {}, info
    info.update(
        state="done",
        languages=OCR_LANGUAGES,
        pages=len(page_numbers),
        lines=sum(len(lines) for lines in result.values()),
    )
    write_json_atomic(
        out_dir / "ocr.json",
        {"source": source_ref, **info, "pages_lines": {str(n): lines for n, lines in result.items()}},
    )
    return result, info


def process_file(
    path: Path,
    project_root: Path,
    out_dir: Path,
    assets_dir: Path,
    source_ref: dict,
    ocr: bool = False,
    progress=None,
) -> dict:
    """Выбирает разбор по виду файла (по расширению сохранённого оригинала)."""
    if file_kind(path.name) == "image":
        return process_image(path, project_root, out_dir, assets_dir, source_ref, progress=progress)
    return process_pdf(path, project_root, out_dir, assets_dir, source_ref, ocr=ocr, progress=progress)


def process_image(
    image_path: Path,
    project_root: Path,
    out_dir: Path,
    assets_dir: Path,
    source_ref: dict,
    progress=None,
) -> dict:
    """Картинка как документ из одной страницы. Результат — в том же виде, что у process_pdf.

    Сбой распознавания текста не делает разбор неудачным: картинка всё равно сохранена
    и видна, а причина попадает в предупреждения.
    """
    report = progress or (lambda _msg: None)
    started = time.monotonic()
    result = {"state": "error", "processor_version": PROCESSOR_VERSION, "started_at": now_iso()}
    try:
        report("Проверка картинки…")
        info = check_image(image_path)
        image = open_upright(image_path)
        report("Изображение для просмотра…")
        rendered = render_image_file(image, assets_dir, project_root)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "pages").mkdir(exist_ok=True)

        warnings = []
        lines, ocr_info = [], {"engine": OCR_ENGINE, "state": "skipped"}
        report("Распознавание текста (Apple Vision; самый первый запуск на компьютере — до ~30 с)…")
        try:
            lines = recognize_regions(image_regions_for_ocr(image))
            ocr_info.update(state="done", languages=OCR_LANGUAGES, lines=len(lines))
            write_json_atomic(
                out_dir / "ocr.json", {"source": source_ref, **ocr_info, "lines": lines}
            )
        except OcrUnavailable as e:
            ocr_info["reason"] = str(e)
            warnings.append(f"Текст с картинки не распознавался: {e}.")
        except Exception as e:  # сбой OCR — не повод терять картинку
            ocr_info.update(state="error", reason=f"{type(e).__name__}: {e}")
            warnings.append(f"Ошибка распознавания текста: {type(e).__name__}: {e}.")
        text = lines_to_markdown(lines)

        tiles_note = (
            f"; увеличенные фрагменты ({len(rendered['tiles'])}): "
            + ", ".join(t["image"] for t in rendered["tiles"])
            if rendered["tiles"]
            else ""
        )
        if ocr_info["state"] != "done":
            text_note = "текст не распознавался"
        elif lines:
            text_note = (
                "текст ниже РАСПОЗНАН OCR (Apple Vision), возможны ошибки; "
                "строки с низкой уверенностью помечены [неуверенно]"
            )
        else:
            text_note = "OCR текста не нашёл"
        header = (
            f"<!-- источник: {source_ref['doc_id']} v{source_ref['version']}, "
            f"файл {source_ref['original_path']}, картинка {info['format']} "
            f"{rendered['width_px']}×{rendered['height_px']} px. "
            f"Изображение: {rendered['image']}{tiles_note}. {text_note[0].upper() + text_note[1:]}. -->\n\n"
        )
        page_file = out_dir / "pages" / "page-0001.md"
        page_file.write_text(header + (text + "\n" if text else ""), encoding="utf-8")
        (out_dir / "document.md").write_text(
            header
            + f"![Изображение]({rendered['image']})\n\n"
            + "Это картинка: главное содержание — на изображении.\n"
            + (f"\n## Распознанный текст (OCR)\n\n{text}\n" if text else ""),
            encoding="utf-8",
        )
        page = {
            "page_no": 1,
            "pdf_page_label": None,
            "printed_page_number": None,
            "header_footer_text": [],
            "width_pt": None,
            "height_pt": None,
            "width_px": rendered["width_px"],
            "height_px": rendered["height_px"],
            "items": len(lines),
            "tables": 0,
            "pictures": 1,
            "text_chars": len(text),
            "text_source": "ocr" if lines else None,  # у PDF текст — из текстового слоя
            "sheet_title_guess": None,
            "markdown": page_file.relative_to(project_root).as_posix(),
            "image": rendered["image"],
            "tiles_grid": rendered["grid"],
            "tiles": rendered["tiles"],
        }
        write_json_atomic(
            out_dir / "pages.json",
            {"source": source_ref, "kind": "image", "page_count": 1, "pages": [page]},
        )
        result.update(
            state="done",
            kind="image",
            width_px=rendered["width_px"],
            height_px=rendered["height_px"],
            page_count=1,
            tables=0,
            images=1 + len(rendered["tiles"]),
            ocr=ocr_info,
            warnings=warnings,
        )
    except FileCheckError as e:
        result["error"] = str(e)
    except Exception as e:  # неожиданная ошибка — сохраняем тип, чтобы было что искать
        result["error"] = f"Непредвиденная ошибка {type(e).__name__}: {e}"
    result["finished_at"] = now_iso()
    result["duration_s"] = round(time.monotonic() - started, 1)
    return result
