"""Скачать шрифты сайта с Google Fonts (лицензия OFL) и записать site/css/fonts.css с локальными путями.

Сайт хранит шрифты у себя, чтобы работать без интернета (в том числе при открытии файла двойным щелчком).
Берём только латиницу и кириллицу. Запуск из корня репозитория:
  uv run python site/tools/get_fonts.py
Чтобы сменить шрифт: поправьте FAMILIES, запустите скрипт, затем --font-* в site/css/site.css.
"""

import re
import urllib.request
from pathlib import Path

SITE = Path(__file__).resolve().parents[1]
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0 Safari/537.36"
FAMILIES = {
    "piazzolla": "Piazzolla:ital,opsz,wght@0,8..30,200..600;1,8..30,200..600",  # заголовки
    "geologica": "Geologica:wght@300..600",  # текст и интерфейс
    "pt-mono": "PT+Mono",  # «чертёжные» подписи, размеры, имена файлов
    "bad-script": "Bad+Script",  # записка заказчика
}
KEEP = {"latin", "cyrillic"}


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})  # с таким заголовком Google отдаёт woff2
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def main() -> None:
    fonts = SITE / "fonts"
    fonts.mkdir(exist_ok=True)
    for old in fonts.glob("*.woff2"):
        old.unlink()
    out = ["/* Шрифты Google Fonts (OFL), сохранены локально: сайт работает без интернета. */"]
    for slug, spec in FAMILIES.items():
        css = get(f"https://fonts.googleapis.com/css2?family={spec}&display=swap").decode()
        for subset, block in re.findall(r"/\* ([a-z-]+) \*/\s*(@font-face \{.*?\})", css, re.S):
            if subset not in KEEP:
                continue
            style = re.search(r"font-style: (\w+)", block).group(1)
            weight = re.search(r"font-weight: ([\d ]+)", block).group(1).replace(" ", "-")
            url = re.search(r"url\((.*?)\)", block).group(1)
            name = f"{slug}-{style}-{weight}-{subset}.woff2"
            (fonts / name).write_bytes(get(url))
            out.append(f"/* {subset} */\n" + block.replace(url, f"../fonts/{name}"))
            print(f"{name}: {(fonts / name).stat().st_size // 1024} KB")
    (SITE / "css" / "fonts.css").write_text("\n".join(out) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
