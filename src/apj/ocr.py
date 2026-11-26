"""Распознавание текста на картинках (OCR) встроенными средствами macOS (Apple Vision).

Работает на этом компьютере, без интернета и ключей. Обёртка — библиотека ocrmac.
Распознанный текст — не точный текст документа: возможны ошибки, а похожие русские
и латинские буквы (К/K, С/C, Р/P) могут перепутаться. Поэтому у каждой строки
хранится уверенность распознавания, а в Markdown неуверенные строки помечаются.
"""

import sys

from PIL import Image

from apj.config import OCR_ENABLED, OCR_LANGUAGES

ENGINE = "apple-vision"
MIN_CONFIDENCE = 0.3  # ниже — скорее мусор (узоры, текстуры), строку не сохраняем
UNSURE_BELOW = 0.6  # строки ниже этой уверенности помечаются «[неуверенно]»


class OcrUnavailable(Exception):
    """OCR выключен или невозможен на этой системе."""


def recognize_lines(image: Image.Image) -> list[dict]:
    """Строки текста сверху вниз: [{"text", "confidence", "bbox_frac": [x0, y0, x1, y1]}].

    bbox_frac — доли ширины/высоты картинки, отсчёт от левого ВЕРХНЕГО угла (как у фрагментов).
    """
    if not OCR_ENABLED:
        raise OcrUnavailable("распознавание текста выключено (APJ_OCR=0)")
    if sys.platform != "darwin":
        raise OcrUnavailable("распознавание текста (Apple Vision) доступно только на macOS")
    try:
        from ocrmac import ocrmac
    except ImportError as e:
        raise OcrUnavailable(f"не установлена библиотека ocrmac: {e}") from e

    raw = ocrmac.OCR(
        image.convert("RGB"),
        recognition_level="accurate",
        language_preference=OCR_LANGUAGES,
        unit="line",
    ).recognize()
    lines = []
    for text, confidence, (x, y, w, h) in raw:
        text = text.strip()
        # отсев: низкая уверенность и строки без букв и цифр («*», «—» — штриховка, засечки размеров).
        # Выше порог не поднимаем: у Vision уверенность грубая, верное «ВВЕРХ» бывает с 0,3.
        if confidence < MIN_CONFIDENCE or not any(ch.isalnum() for ch in text):
            continue
        # Vision отсчитывает y от НИЖНЕГО края — переворачиваем
        box = [x, 1 - (y + h), x + w, 1 - y]
        lines.append(
            {
                "text": text,
                "confidence": round(float(confidence), 2),
                "bbox_frac": [round(min(max(v, 0.0), 1.0), 4) for v in box],
            }
        )
    return lines


def lines_to_markdown(lines: list[dict]) -> str:
    return "\n".join(
        line["text"] + (" [неуверенно]" if line["confidence"] < UNSURE_BELOW else "")
        for line in lines
    )


def recognize_regions(regions) -> list[dict]:
    """OCR по частям большой картинки: regions — [(PIL-картинка части, [x0, y0, x1, y1] доли целого)].

    Мелкий текст на большом листе Vision на целой странице пропускает, а на увеличенном фрагменте
    читает. Координаты строк пересчитываются в доли целого; строки-дубли из зоны перекрытия
    соседних фрагментов (тот же текст почти в том же месте) убираются.
    """
    merged: list[dict] = []
    for image, (x0, y0, x1, y1) in regions:
        for line in recognize_lines(image):
            bx0, by0, bx1, by1 = line["bbox_frac"]
            box = [x0 + bx0 * (x1 - x0), y0 + by0 * (y1 - y0), x0 + bx1 * (x1 - x0), y0 + by1 * (y1 - y0)]
            line = {**line, "bbox_frac": [round(v, 4) for v in box]}
            if not any(_same_line(line, kept) for kept in merged):
                merged.append(line)
    # сверху вниз, слева направо (строки одной высоты с точностью ~1% страницы — одна «строка»)
    merged.sort(key=lambda ln: (round(ln["bbox_frac"][1] * 100), ln["bbox_frac"][0]))
    return merged


def _same_line(new: dict, kept: dict, tolerance: float = 0.01) -> bool:
    """Та же надпись, что уже сохранённая kept, — распознанная на соседнем фрагменте.

    Если новая полнее (сохранённую обрезал край фрагмента), сохранённая заменяется новой.
    """
    tn, tk = new["text"].replace(" ", ""), kept["text"].replace(" ", "")
    if not (tn in tk or tk in tn):
        return False
    nx0, ny0, nx1, ny1 = new["bbox_frac"]
    kx0, ky0, kx1, ky1 = kept["bbox_frac"]
    # на одной высоте и рамки пересекаются по горизонтали (обрезанная надпись начинается там же)
    close = abs((ny0 + ny1) / 2 - (ky0 + ky1) / 2) < tolerance and min(nx1, kx1) > max(nx0, kx0)
    if close and len(tn) > len(tk):
        kept.update(text=new["text"], bbox_frac=new["bbox_frac"], confidence=new["confidence"])
    return close
