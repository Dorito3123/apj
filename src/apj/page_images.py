"""Изображения страниц: чтобы помощник мог посмотреть на схему, а не только на извлечённый текст.

На чертежах текстовый слой — это россыпь подписей и размеров без привязки к месту.
Смысл схемы помощник понимает по картинке. Поэтому для каждой страницы сохраняем:
  - обзор: вся страница, длинная сторона IMAGE_LONG_EDGE_PX;
  - фрагменты (для крупных листов): сетка частей с перекрытием, каждая того же размера
    в пикселях — то есть увеличенная. Иначе мелкие размеры на большом листе не прочитать.

Модели Claude уменьшают изображения длиннее ~1568 px, поэтому крупнее сохранять бессмысленно.

Файлы-картинки (PNG, JPG — скриншоты, фото, референсы) обрабатываются так же, как одна страница:
обзор + фрагменты, если картинка намного больше обзора (render_image_file).
"""

import io
import math
from pathlib import Path

import pypdfium2 as pdfium
from PIL import Image, ImageOps

IMAGE_LONG_EDGE_PX = 1568
TILE_MAX_SIDE_PT = 700  # фрагмент покрывает не больше ~25 см листа -> ~3 пикселя на пункт
TILE_IF_LONGER_THAN_PT = 900  # A4 (842 pt) не режем, A3 и крупнее — режем
TILE_OVERLAP = 0.08  # перекрытие соседних фрагментов, чтобы подпись на стыке не потерялась
# Картинку режем, только если она больше обзора вдвое (фото чертежа 4032 px — да,
# скриншот экрана ~2900 px — нет): в обзоре теряется больше половины деталей.
IMAGE_TILE_IF_LONGER_THAN_PX = 2 * IMAGE_LONG_EDGE_PX
# Для распознавания текста страница рендерится крупнее, чем для просмотра: мелкие подписи
# на листе 55×30 см иначе не читаются. 4000 px — ~185 dpi для такого листа, ~340 dpi для A4.
OCR_RENDER_LONG_EDGE_PX = 4000
OCR_TILE_SCALE = 3  # пикселей на пункт для фрагментов крупного листа (~216 dpi)
# Чертежи хорошо сжимаются в PNG и остаются чёткими. Визуализации и фото в PNG
# весят мегабайты — если PNG тяжелее этого порога, сохраняем JPEG.
PNG_MAX_BYTES = 600_000
JPEG_QUALITY = 85


def _grid(width_pt: float, height_pt: float) -> tuple[int, int]:
    if max(width_pt, height_pt) <= TILE_IF_LONGER_THAN_PT:
        return 1, 1
    return math.ceil(width_pt / TILE_MAX_SIDE_PT), math.ceil(height_pt / TILE_MAX_SIDE_PT)


def _render(page, crop_frac: tuple[float, float, float, float], path_stem: Path) -> Path:
    """crop_frac — (x0, y0, x1, y1) доли страницы, отсчёт от левого ВЕРХНЕГО угла.

    Возвращает путь к сохранённому файлу (.png или .jpg).
    """
    w, h = page.get_size()
    x0, y0, x1, y1 = crop_frac
    region_w, region_h = (x1 - x0) * w, (y1 - y0) * h
    scale = IMAGE_LONG_EDGE_PX / max(region_w, region_h)
    # pdfium обрезает поля в пунктах: слева, снизу, справа, сверху
    crop = (x0 * w, (1 - y1) * h, (1 - x1) * w, y0 * h)
    image = page.render(scale=scale, crop=crop).to_pil()
    return _save(image, path_stem)


def _save(image: Image.Image, path_stem: Path) -> Path:
    """PNG, если он лёгкий (чертежи, скриншоты), иначе JPEG (фото, визуализации)."""
    if image.mode not in ("RGB", "RGBA", "L", "LA"):
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    if buf.tell() <= PNG_MAX_BYTES:
        path = path_stem.with_suffix(".png")
        path.write_bytes(buf.getvalue())
    else:
        path = path_stem.with_suffix(".jpg")
        _flatten(image).save(path, format="JPEG", quality=JPEG_QUALITY)
    return path


def _flatten(image: Image.Image) -> Image.Image:
    """В JPEG нет прозрачности: прозрачный фон делаем белым, а не чёрным."""
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image, mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def _fit(image: Image.Image) -> Image.Image:
    """Уменьшает до IMAGE_LONG_EDGE_PX по длинной стороне. Не увеличивает."""
    scale = IMAGE_LONG_EDGE_PX / max(image.size)
    if scale >= 1:
        return image
    size = (round(image.width * scale), round(image.height * scale))
    return image.resize(size, Image.Resampling.LANCZOS)


def open_upright(image_path: Path) -> Image.Image:
    """Открывает картинку в правильном положении.

    Фото с телефона хранят поворот отдельно (EXIF) — применяем, чтобы картинка не лежала на боку.
    """
    with Image.open(image_path) as opened:
        image = ImageOps.exif_transpose(opened)
        image.load()
    return image


def render_image_file(image: Image.Image, assets_dir: Path, project_root: Path) -> dict:
    """Обзор и фрагменты для картинки (из open_upright). Возвращает то же, что одна страница PDF:
    {"image": ..., "grid": [рядов, столбцов], "tiles": [...], "width_px", "height_px"}.
    """
    assets_dir.mkdir(parents=True, exist_ok=True)
    rel = lambda p: p.relative_to(project_root).as_posix()  # noqa: E731
    w, h = image.size
    overview = _save(_fit(image), assets_dir / "page-0001")

    tiles, rows, cols = [], 1, 1
    if max(w, h) > IMAGE_TILE_IF_LONGER_THAN_PX:
        cols, rows = math.ceil(w / IMAGE_LONG_EDGE_PX), math.ceil(h / IMAGE_LONG_EDGE_PX)
        for r in range(rows):
            for c in range(cols):
                x0 = max(0.0, c / cols - TILE_OVERLAP / 2)
                x1 = min(1.0, (c + 1) / cols + TILE_OVERLAP / 2)
                y0 = max(0.0, r / rows - TILE_OVERLAP / 2)
                y1 = min(1.0, (r + 1) / rows + TILE_OVERLAP / 2)
                part = image.crop((round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h)))
                tile = _save(_fit(part), assets_dir / f"page-0001_r{r + 1}c{c + 1}")
                tiles.append(
                    {
                        "image": rel(tile),
                        "row": r + 1,
                        "col": c + 1,
                        "bbox_frac": [round(v, 3) for v in (x0, y0, x1, y1)],
                    }
                )
    return {"image": rel(overview), "grid": [rows, cols], "tiles": tiles, "width_px": w, "height_px": h}


def render_page_images(pdf_path: Path, assets_dir: Path, project_root: Path) -> dict[int, dict]:
    """Рендерит все страницы. Возвращает {номер страницы: {"image": ..., "tiles": [...]}}.

    Пути — относительно корня проекта, как в manifest.json.
    """
    assets_dir.mkdir(parents=True, exist_ok=True)
    rel = lambda p: p.relative_to(project_root).as_posix()  # noqa: E731
    result = {}
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for i in range(len(pdf)):
            page_no = i + 1
            page = pdf[i]
            overview = _render(page, (0, 0, 1, 1), assets_dir / f"page-{page_no:04d}")

            cols, rows = _grid(*page.get_size())
            tiles = []
            if cols * rows > 1:
                for r in range(rows):
                    for c in range(cols):
                        x0 = max(0.0, c / cols - TILE_OVERLAP / 2)
                        x1 = min(1.0, (c + 1) / cols + TILE_OVERLAP / 2)
                        y0 = max(0.0, r / rows - TILE_OVERLAP / 2)
                        y1 = min(1.0, (r + 1) / rows + TILE_OVERLAP / 2)
                        tile = _render(
                            page, (x0, y0, x1, y1), assets_dir / f"page-{page_no:04d}_r{r + 1}c{c + 1}"
                        )
                        tiles.append(
                            {
                                "image": rel(tile),
                                "row": r + 1,  # ряды сверху вниз
                                "col": c + 1,  # столбцы слева направо
                                "bbox_frac": [round(v, 3) for v in (x0, y0, x1, y1)],
                            }
                        )
            page.close()
            result[page_no] = {"image": rel(overview), "grid": [rows, cols], "tiles": tiles}
    finally:
        pdf.close()
    return result


def _grid_regions(cols: int, rows: int) -> list[tuple[float, float, float, float]]:
    regions = []
    for r in range(rows):
        for c in range(cols):
            regions.append(
                (
                    max(0.0, c / cols - TILE_OVERLAP / 2),
                    max(0.0, r / rows - TILE_OVERLAP / 2),
                    min(1.0, (c + 1) / cols + TILE_OVERLAP / 2),
                    min(1.0, (r + 1) / rows + TILE_OVERLAP / 2),
                )
            )
    return regions


def iter_pages_for_ocr(pdf_path: Path, page_numbers: list[int]):
    """По одной странице: (номер, [(картинка части, доли страницы), …]) в разрешении для OCR.

    Обычная страница — целиком (OCR_RENDER_LONG_EDGE_PX). Крупный лист — той же сеткой фрагментов,
    что и для просмотра, по OCR_TILE_SCALE пикселей на пункт: мелкие размеры иначе не читаются.
    Страницы рендерятся по одной, чтобы не держать все в памяти.
    """
    pdf = pdfium.PdfDocument(str(pdf_path))
    try:
        for page_no in page_numbers:
            page = pdf[page_no - 1]
            w, h = page.get_size()
            cols, rows = _grid(w, h)
            if cols * rows == 1:
                scale = OCR_RENDER_LONG_EDGE_PX / max(w, h)
                parts = [(page.render(scale=scale).to_pil(), (0.0, 0.0, 1.0, 1.0))]
            else:
                parts = []
                for x0, y0, x1, y1 in _grid_regions(cols, rows):
                    crop = (x0 * w, (1 - y1) * h, (1 - x1) * w, y0 * h)
                    parts.append((page.render(scale=OCR_TILE_SCALE, crop=crop).to_pil(), (x0, y0, x1, y1)))
            page.close()
            yield page_no, parts
    finally:
        pdf.close()


def image_regions_for_ocr(image: Image.Image) -> list[tuple[Image.Image, tuple]]:
    """Части картинки для OCR: большую — сеткой в исходном разрешении, обычную — целиком."""
    w, h = image.size
    if max(w, h) <= IMAGE_TILE_IF_LONGER_THAN_PX:
        return [(image, (0.0, 0.0, 1.0, 1.0))]
    cols, rows = math.ceil(w / IMAGE_LONG_EDGE_PX), math.ceil(h / IMAGE_LONG_EDGE_PX)
    return [
        (image.crop((round(x0 * w), round(y0 * h), round(x1 * w), round(y1 * h))), (x0, y0, x1, y1))
        for x0, y0, x1, y1 in _grid_regions(cols, rows)
    ]
