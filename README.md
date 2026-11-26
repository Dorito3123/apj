<div align="center">

<img src="site/img/hero.webp" alt="ATELIER — дом у воды" width="100%">

# Apj · ATELIER

**ИИ-консультант, который погружается в материалы дизайн-проекта**
чертежи, сканы, визуализации, референсы — и отвечает со ссылками на страницу документа

[![Сайт](https://img.shields.io/badge/сайт-dorito3123.github.io%2Fapj-B78361?style=for-the-badge)](https://dorito3123.github.io/apj/)

![Status](https://img.shields.io/badge/status-early%20prototype-orange)
![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Streamlit](https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Docling](https://img.shields.io/badge/parsing-Docling-183440)
![macOS](https://img.shields.io/badge/platform-macOS-000000?logo=apple&logoColor=white)

</div>

> [!WARNING]
> **Это ранняя тестовая версия проекта, который в активной разработке.**
> Код сырой, возможны ошибки, интерфейс и формат данных будут меняться.
> Сайт-презентация показывает задуманный продукт: демо на нём — заранее написанный сценарий.

---

## Идея

Дизайнер или заказчик загружает документы проекта — альбом чертежей на 50+ страниц, сканы, фото-референсы.
Apj разбирает их **локально на Mac** и превращает в базу знаний, с которой работает ИИ-помощник:

- 💬 **отвечает на вопросы по проекту** со ссылкой на документ, версию и страницу — `[doc-001 v1, стр. 17]`;
- 🔎 **ищет** по всем документам с учётом форм слов и ошибок распознавания;
- 📝 **ведёт журнал решений** и открытых вопросов;
- 🎨 **предлагает идеи-визуализации**: Claude придумывает, ChatGPT рисует.

## Возможности

| | |
|---|---|
| 📄 **Разбор PDF** | текст, таблицы, структура через Docling; изображения страниц и увеличенные фрагменты больших листов A1–A0 |
| 👁 **OCR** | Apple Vision (RU + EN) для сканов, визуализаций и чертежей с текстом-кривыми |
| 🗂 **Версии** | оригиналы хранятся байт в байт (SHA-256), актуальную версию выбирает человек |
| 🤖 **Папка для помощника** | разделы по страницам, указатель `INDEX.md`, паспорт `PROJECT.md`, инструкции агенту |
| 🔎 **Поиск** | стемминг, шифры, типичные ошибки OCR (`м²`/`м2`, `K`/`К`), фрагменты с источником |
| 🎨 **Идеи** | задания для gpt-image-2 через Codex CLI в песочнице, галерея «исходник → варианты» |
| 🔒 **Приватность** | документы обрабатываются локально, API-ключи не нужны |

## Как это работает

```
PDF / PNG / JPG
   │  проверка, SHA-256, копия оригинала
   ▼
Docling + Apple Vision OCR ──► текст, таблицы, изображения страниц
   ▼
разделы sections/*.md  ──►  INDEX.md · PROJECT.md · AGENTS.md
   ▼
Claude Code в папке проекта ──► ответы со ссылками на страницы
```

## Стек

**Python 3.12** · uv · Docling · Streamlit · Apple Vision (ocrmac) · snowballstemmer · pytest ·
Claude Code / Codex CLI · сайт — чистые HTML / CSS / JS, GitHub Pages

## Быстрый старт

Нужны macOS и [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/Dorito3123/apj.git
cd apj
uv sync
uv run apj ui            # интерфейс: http://127.0.0.1:8501
```

<details>
<summary><b>Команды CLI</b></summary>

```bash
uv run apj init my-project --title "Мой проект"
uv run apj add my-project album.pdf --title "Альбом" --purpose "Планировки" --status current
uv run apj add my-project lamp.png --title "Лампа" --status reference
uv run apj add my-project album_v2.pdf --version-of doc-001 --note "Исправлен план 2 этажа"
uv run apj search my-project "душевая стойка"
uv run apj idea my-project "стены — топлёное молоко, светлый дуб" --from doc-002 --draw
uv run apj build my-project
uv run apj --help
```

Консультация: `cd ~/ApjProjects/my-project && claude`

</details>

<details>
<summary><b>Структура папки проекта</b></summary>

```
~/ApjProjects/my-project/
  AGENTS.md, CLAUDE.md      инструкции помощнику
  PROJECT.md, INDEX.md      паспорт проекта и указатель документов
  DECISIONS.md              подтверждённые решения
  OPEN_QUESTIONS.md         неизвестное и противоречия
  manifest.json             документы, версии, хеши, статусы
  originals/                оригиналы байт в байт
  prepared/                 текст, JSON, разделы по страницам
  assets/                   изображения страниц и фрагменты
  ideas/                    задания и результаты идей
```

</details>

<details>
<summary><b>Известные ограничения</b></summary>

- Работает только на macOS (OCR через Apple Vision).
- Чертёж программа не «понимает»: смысл схемы помощник выводит по изображению страницы.
- OCR ошибается в символах (`м²` → `м2`); поиск часть ошибок сглаживает.
- Поиск словарный, без смысловых синонимов.
- Таблица, перенесённая на следующую страницу, становится двумя таблицами.

Проверено на реальном альбоме: 53 страницы, 321 МБ — разбор с OCR ~57 с на MacBook Pro M4.

</details>

## Сайт-презентация

**[dorito3123.github.io/apj](https://dorito3123.github.io/apj/)** — промо-сайт ATELIER: сцены при прокрутке,
интерактивное демо консультанта с автопоказом, пример проекта «Дом у воды». Код — в папке [`site/`](site/).

## Тесты

```bash
uv run pytest
```
