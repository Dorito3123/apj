"""Интерфейс в браузере (Streamlit). Запуск: uv run apj ui

Streamlit перезапускает этот файл сверху вниз при каждом действии пользователя.
Поэтому всё состояние берётся из файлов проекта (manifest.json, context.json),
а в памяти браузера (st.session_state) хранится только выбранный проект.
"""

import json
import subprocess
import tempfile
from pathlib import Path

import streamlit as st

from apj.config import MAX_FILE_SIZE_MB, MAX_PAGES, PROCESSOR_VERSION, projects_dir
from apj.assistant_folder import GENERATED, HUMAN_OWNED, build_assistant_folder, edited_by_human
from apj.pipeline import STATUS_LABELS, add_document, refresh_assistant_folder, reprocess
from apj.ideas import MAX_VARIANTS, IdeaError, create_task, draw, list_ideas, resolve_source
from apj.processing import SUPPORTED_SUFFIXES
from apj.search import search, source_line
from apj.storage import CONTEXT_FIELDS, Project, list_projects, slugify

STATE_LABELS = {"done": "✅ готово", "error": "❌ ошибка", "pending": "⏳ не обработан"}
LONG_CONTEXT_FIELDS = {"description", "goal", "constraints", "open_questions"}


# ---------- боковая панель: выбор и создание проекта ----------


def sidebar() -> Project | None:
    st.sidebar.title("Apj")
    st.sidebar.caption(f"Папка проектов: `{projects_dir()}`")

    projects = list_projects()
    with st.sidebar.expander("➕ Новый проект", expanded=not projects):
        with st.form("new_project", clear_on_submit=True):
            title = st.text_input("Название проекта")
            slug = st.text_input(
                "Имя папки (латиница)", help="Можно оставить пустым — имя получится из названия"
            )
            if st.form_submit_button("Создать"):
                if not title.strip():
                    st.error("Введите название проекта.")
                else:
                    try:
                        project = Project.create(slug.strip() or slugify(title), title.strip())
                    except (ValueError, FileExistsError) as e:
                        st.error(str(e))
                    else:
                        refresh_assistant_folder(project)
                        st.session_state.project = project.slug
                        st.rerun()

    if not projects:
        return None
    slugs = [p.slug for p in projects]
    titles = {p.slug: p.load_context()["title"] for p in projects}
    if st.session_state.get("project") not in slugs:
        st.session_state.project = slugs[0]
    slug = st.sidebar.radio(
        "Проект", slugs, key="project", format_func=lambda s: f"{titles[s]}  ·  {s}"
    )
    return Project(projects_dir() / slug)


# ---------- вкладка «Контекст» ----------


def context_tab(project: Project) -> None:
    st.caption(
        "Контекст вводите вы — программа его не меняет. Неизвестные поля оставьте пустыми. "
        "Из этих полей позже соберётся паспорт проекта PROJECT.md."
    )
    context = project.load_context()
    # Ключи виджетов включают имя проекта, чтобы поля разных проектов не смешивались.
    with st.form(f"context_{project.slug}"):
        values = {}
        for key, label in CONTEXT_FIELDS:
            widget = st.text_area if key in LONG_CONTEXT_FIELDS else st.text_input
            values[key] = widget(label, context.get(key, ""), key=f"ctx_{project.slug}_{key}")
        if st.form_submit_button("Сохранить контекст", type="primary"):
            project.save_context(values)
            refresh_assistant_folder(project, st.warning)  # PROJECT.md собирается из контекста
            st.success("Контекст сохранён.")
    if context.get("updated_at"):
        st.caption(f"Последнее сохранение: {context['updated_at']}")


# ---------- вкладка «Документы» ----------


def documents_tab(project: Project) -> None:
    st.subheader("Добавить файл")
    st.caption(
        "PDF — документы и чертежи; PNG и JPG — скриншоты, фото, референсы "
        "(например, понравившаяся лампа — со статусом «референс»). "
        f"Пределы: до {MAX_FILE_SIZE_MB} МБ и {MAX_PAGES} страниц на файл. "
        "Файл обрабатывается на этом компьютере и никуда не отправляется."
    )
    docs = {d["doc_id"]: d for d in project.load_manifest()["documents"]}
    with st.form(f"upload_{project.slug}", clear_on_submit=True):
        file = st.file_uploader(
            "Файл (PDF, PNG, JPG)",
            type=[suffix.lstrip(".") for suffix in SUPPORTED_SUFFIXES],
            max_upload_size=MAX_FILE_SIZE_MB,
        )
        version_of = st.selectbox(
            "Что это",
            [None, *docs],
            format_func=lambda d: "Новый документ"
            if d is None
            else f"Новая версия: {d} — {docs[d]['title']}",
            key=f"upload_target_{project.slug}",
        )
        title = st.text_input(
            "Название документа", help="Для нового документа; если пусто — имя файла"
        )
        purpose = st.text_area("Назначение: что это за документ и зачем он нужен (для нового документа)")
        status = st.selectbox("Статус", list(STATUS_LABELS), format_func=STATUS_LABELS.get)
        note = st.text_input("Что изменилось в этой версии", help="Для новой версии")
        docling_ocr = st.checkbox(
            "Скан с таблицами: OCR внутри Docling",
            help="Страницы без текста распознаются и без этого — построчно. Эта настройка восстанавливает "
            "заголовки и таблицы в сканах, но склеивает строки и чаще ошибается в символах.",
        )
        make_current = st.checkbox(
            "Сразу выбрать новую версию актуальной",
            help="Иначе актуальной остаётся прежняя версия — её можно сменить в списке ниже",
        )
        submitted = st.form_submit_button("Подготовить", type="primary")

    if submitted:
        if file is None:
            st.error("Выберите файл.")
        else:
            with tempfile.TemporaryDirectory() as tmp:
                # во временной копии сохраняем расширение: по нему выбирается способ разбора
                upload = Path(tmp) / f"upload{Path(file.name).suffix.lower()}"
                upload.write_bytes(file.getbuffer())
                with st.status(f"Подготовка «{file.name}»…", expanded=True) as box:
                    result = add_document(
                        project,
                        upload,
                        title.strip(),
                        purpose.strip(),
                        status,
                        original_name=file.name,
                        progress=box.write,
                        version_of=version_of,
                        note=note,
                        make_current=make_current,
                        ocr=docling_ocr,
                    )
                    box.update(label=result.message, state="complete" if result.ok else "error")
            if not result.ok:
                st.error(result.message)

    st.subheader("Документы проекта")
    documents_list(project)


def documents_list(project: Project) -> None:
    manifest = project.load_manifest()
    if not manifest["documents"]:
        st.info("Документов пока нет.")
        return
    for doc in manifest["documents"]:
        with st.container(border=True):
            st.markdown(f"#### {doc['title']} · `{doc['doc_id']}`")
            if doc.get("purpose"):
                st.caption(f"Назначение: {doc['purpose']}")
            # новые версии сверху
            for ver in sorted(doc["versions"], key=lambda v: v["version"], reverse=True):
                version_row(project, doc, ver)
            edit_form(project, doc)


def version_row(project: Project, doc: dict, ver: dict) -> None:
    p = ver["processing"]
    current = " ⭐ **выбрана актуальной**" if ver["version"] == doc["current_version"] else ""
    st.markdown(
        f"`v{ver['version']}`{current} · статус: {STATUS_LABELS.get(ver['status'], ver['status'])} · "
        f"{STATE_LABELS.get(p['state'], p['state'])} · файл `{ver['original_filename']}`, "
        f"{ver['size_bytes'] / 1024 / 1024:.1f} МБ, добавлен {ver['added_at'][:16].replace('T', ' ')}"
    )
    if ver.get("note"):
        st.caption(f"Что изменилось: {ver['note']}")
    if p["state"] == "done":
        if p.get("kind") == "image":
            what = f"Картинка {p['width_px']}×{p['height_px']} px, изображений для просмотра {p['images']}"
        else:
            what = f"Страниц {p['page_count']}, таблиц {p['tables']}, изображений {p.get('images', 0)}"
            ocr = p.get("ocr") if isinstance(p.get("ocr"), dict) else {}
            if ocr.get("state") == "done":
                what += f", OCR страниц без текста: {ocr['pages']}"
        st.caption(f"{what}; разбор {p['duration_s']} с, обработчик {p['processor_version']}")
        for w in p.get("warnings", []):
            st.warning(w)
    elif p.get("error"):
        st.error(p["error"])
    outdated = p["state"] == "done" and p.get("processor_version") != PROCESSOR_VERSION
    if p["state"] != "done" or outdated:
        key = f"retry_{project.slug}_{doc['doc_id']}_{ver['version']}"
        label = "Разобрать заново новой версией обработчика" if outdated else "Повторить разбор"
        if st.button(label, key=key):
            with st.spinner("Разбор…"):
                result = reprocess(project, doc["doc_id"], ver["version"])
            (st.success if result.ok else st.error)(result.message)
            st.rerun()


def edit_form(project: Project, doc: dict) -> None:
    """Подписи человека: меняются без повторного разбора, и разбор их не затирает."""
    doc_id = doc["doc_id"]
    versions = [v["version"] for v in doc["versions"]]
    with st.expander("Изменить подписи и актуальную версию"):
        with st.form(f"edit_{project.slug}_{doc_id}"):
            title = st.text_input("Название", doc["title"])
            purpose = st.text_area("Назначение", doc.get("purpose", ""))
            current = st.selectbox(
                "Актуальная версия",
                versions,
                index=versions.index(doc["current_version"]),
                format_func=lambda n: f"v{n}",
                help="Её помощник и поиск будут использовать по умолчанию",
            )
            statuses, notes = {}, {}
            for ver in doc["versions"]:
                n = ver["version"]
                left, right = st.columns([1, 2])
                statuses[n] = left.selectbox(
                    f"Статус v{n}",
                    list(STATUS_LABELS),
                    index=list(STATUS_LABELS).index(ver["status"]),
                    format_func=STATUS_LABELS.get,
                )
                notes[n] = right.text_input(f"Что изменилось в v{n}", ver.get("note", ""))
            if st.form_submit_button("Сохранить подписи"):
                try:
                    if (title, purpose, current) != (
                        doc["title"], doc.get("purpose", ""), doc["current_version"]
                    ):
                        project.edit_document(
                            doc_id, title=title, purpose=purpose, current_version=current
                        )
                    for ver in doc["versions"]:
                        n = ver["version"]
                        if statuses[n] != ver["status"] or notes[n] != ver.get("note", ""):
                            project.edit_version(doc_id, n, status=statuses[n], note=notes[n])
                except ValueError as e:
                    st.error(str(e))
                else:
                    refresh_assistant_folder(project)  # подписи попадают в INDEX.md
                    st.rerun()


# ---------- вкладка «Просмотр» ----------


def strip_header(markdown: str) -> str:
    """Убирает служебную шапку <!-- источник: ... --> перед показом."""
    if markdown.startswith("<!--"):
        return markdown.split("-->", 1)[1].lstrip()
    return markdown


def view_tab(project: Project) -> None:
    manifest = project.load_manifest()
    ready = [
        (doc, ver)
        for doc in manifest["documents"]
        for ver in sorted(doc["versions"], key=lambda v: v["version"], reverse=True)
        if ver["processing"]["state"] == "done"
    ]
    # сначала актуальные версии, затем история
    ready.sort(key=lambda dv: dv[1]["version"] != dv[0]["current_version"])
    if not ready:
        st.info("Нет подготовленных документов.")
        return

    doc, ver = st.selectbox(
        "Документ",
        ready,
        format_func=lambda dv: f"{dv[0]['title']} — {dv[0]['doc_id']} v{dv[1]['version']}"
        + (" ⭐" if dv[1]["version"] == dv[0]["current_version"] else ""),
        key=f"view_doc_{project.slug}",
    )
    pages_info = json.loads(
        (project.root / ver["processing"]["outputs"]["pages"]).read_text(encoding="utf-8")
    )
    pages = pages_info["pages"]
    page = st.selectbox(
        "Страница",
        pages,
        format_func=lambda pg: f"стр. {pg['page_no']}"
        + (f" — {pg['sheet_title_guess']}" if pg.get("sheet_title_guess") else ""),
        key=f"view_page_{project.slug}_{doc['doc_id']}_{ver['version']}",
    )

    original = project.root / ver["original_path"]
    is_image = pages_info.get("kind") == "image"
    if is_image:
        ocr = ver["processing"].get("ocr")
        if not isinstance(ocr, dict) or ocr.get("state") != "done":
            text_fact = "текст на картинке не распознавался"
        elif page["text_chars"]:
            text_fact = f"распознано строк текста: {ocr['lines']} (OCR, возможны ошибки)"
        else:
            text_fact = "текста на картинке не найдено"
        facts = [f"картинка {page['width_px']}×{page['height_px']} px", text_fact]
    else:
        facts = [
            f"физическая страница {page['page_no']} из {pages_info['page_count']}",
            f"метка в PDF: {page['pdf_page_label'] or 'не задана'}",
            f"название листа (догадка): {page.get('sheet_title_guess') or '—'}",
            f"символов текста: {page.get('text_chars', 0)}, таблиц: {page['tables']}, картинок: {page.get('pictures', 0)}",
        ]
        source = {
            "ocr": "текст распознан OCR — возможны ошибки",
            "docling_ocr": "текст мог быть частично распознан OCR (--ocr)",
        }.get(page.get("text_source"))
        if source:
            facts.append(source)
    st.caption(" · ".join(facts))
    if st.button("Открыть оригинал", key=f"open_{project.slug}_{doc['doc_id']}_{ver['version']}"):
        subprocess.run(["open", str(original)], check=False)  # откроется в Просмотре macOS
        st.toast(
            f"Открыт {original.name}"
            + ("" if is_image else f" — перейдите на страницу {page['page_no']}")
        )

    left, right = st.columns(2)
    with left:
        st.markdown("**Изображение**" if is_image else "**Изображение страницы**")
        st.image(str(project.root / page["image"]), width="stretch")
        if page.get("tiles"):
            with st.expander(f"Увеличенные фрагменты ({len(page['tiles'])})"):
                rows, cols = page["tiles_grid"]
                for r in range(1, rows + 1):
                    columns = st.columns(cols)
                    for tile in (t for t in page["tiles"] if t["row"] == r):
                        columns[tile["col"] - 1].image(
                            str(project.root / tile["image"]),
                            caption=f"ряд {tile['row']}, столбец {tile['col']}",
                            width="stretch",
                        )
    if is_image:
        with right:
            st.markdown("**Подписи**")
            st.markdown(
                f"Статус: {STATUS_LABELS.get(ver['status'], ver['status'])}  \n"
                f"Назначение: {doc.get('purpose') or '—'}"
                + (f"  \nЧто изменилось: {ver['note']}" if ver.get("note") else "")
            )
            st.caption(
                "Что изображено, программа не понимает — только читает текст. Опишите в назначении, "
                "что на картинке и чем она важна (например, «нравится форма и тёплый свет»)."
            )
            body = strip_header((project.root / page["markdown"]).read_text(encoding="utf-8"))
            if body.strip():
                st.markdown("**Распознанный текст (OCR)**")
                st.text(body)  # как есть, построчно, без разметки Markdown
        return
    with right:
        st.markdown("**Извлечённый текст страницы**")
        page_md = (project.root / page["markdown"]).read_text(encoding="utf-8")
        rendered, raw = st.tabs(["Как читается", "Исходный Markdown"])
        with rendered:
            body = strip_header(page_md)
            if body.strip():
                st.markdown(body)
            else:
                st.info("Текста на странице не извлечено — содержание только на изображении.")
        with raw:
            st.code(page_md, language="markdown", wrap_lines=True)
        if page.get("header_footer_text"):
            st.caption("Колонтитулы: " + " · ".join(page["header_footer_text"]))

    with st.expander("Весь документ (document.md)"):
        st.markdown(
            (project.root / ver["processing"]["outputs"]["markdown"]).read_text(encoding="utf-8")
        )


# ---------- вкладка «Поиск» ----------

SEARCH_PAGE = 10


def search_tab(project: Project) -> None:
    st.caption(
        "Тот же поиск, которым пользуется помощник: учитывает формы слов и шифры, "
        "показывает короткие фрагменты с источником. По умолчанию — только актуальные версии."
    )
    with st.form(f"search_{project.slug}"):
        query = st.text_input("Что найти", key=f"q_{project.slug}")
        history = st.checkbox("Искать и в неактуальных версиях", key=f"hist_{project.slug}")
        if st.form_submit_button("Найти", type="primary"):
            st.session_state[f"skip_{project.slug}"] = 0
    if not query.strip():
        return
    skip = st.session_state.get(f"skip_{project.slug}", 0)
    result = search(project, query, limit=SEARCH_PAGE, skip=skip, history=history)
    if not result.hits:
        st.info("Ничего не найдено. Попробуйте другие слова; страницы без текста — по названиям листов.")
        return
    st.caption(f"Найдено разделов: {result.total}, показаны {skip + 1}–{skip + len(result.hits)}")
    for hit in result.hits:
        with st.container(border=True):
            st.markdown(f"**{source_line(hit)}**  \nДокумент: «{hit.doc['title']}»")
            if hit.snippet:
                st.text(hit.snippet)
            with st.expander("Раздел целиком"):
                st.markdown((project.root / hit.section["path"]).read_text(encoding="utf-8"))
                st.image(str(project.root / hit.section["image"]), width="stretch")
    left, right = st.columns(2)
    if skip and left.button("← Предыдущие", key=f"prev_{project.slug}"):
        st.session_state[f"skip_{project.slug}"] = max(0, skip - SEARCH_PAGE)
        st.rerun()
    if result.total > skip + len(result.hits) and right.button("Следующие →", key=f"next_{project.slug}"):
        st.session_state[f"skip_{project.slug}"] = skip + SEARCH_PAGE
        st.rerun()


# ---------- вкладка «Идеи» ----------


def ideas_tab(project: Project) -> None:
    st.caption(
        "Картинки-идеи рисует ChatGPT через Codex — по вашей подписке, на серверах OpenAI "
        "(~1–1,5 мин на картинку, расходует лимиты подписки). Исходник и описание уходят в OpenAI. "
        "Это предложения для обсуждения, а не документы проекта. Обычно задания создаёт помощник Claude "
        "в разговоре; здесь можно сделать это вручную."
    )
    docs = [
        d for d in project.load_manifest()["documents"]
        if any(v["version"] == d["current_version"] and v["processing"]["state"] == "done" for v in d["versions"])
    ]
    mode = st.radio(
        "Что сделать", ["Нарисовать с нуля", "Переделать картинку или страницу"],
        horizontal=True, key=f"idea_mode_{project.slug}",
    )
    doc_id, page_no = None, None
    if mode.startswith("Переделать"):
        if not docs:
            st.info("Нет подготовленных документов для переделки.")
            return
        titles = {d["doc_id"]: d["title"] for d in docs}
        doc_id = st.selectbox(
            "Исходник", list(titles), format_func=lambda d: f"{d} — {titles[d]}", key=f"idea_doc_{project.slug}"
        )
        doc = next(d for d in docs if d["doc_id"] == doc_id)
        ver = next(v for v in doc["versions"] if v["version"] == doc["current_version"])
        if ver["processing"].get("kind") != "image":
            page_no = st.number_input(
                "Страница", 1, ver["processing"]["page_count"], 1, key=f"idea_page_{project.slug}"
            )
    with st.form(f"idea_{project.slug}"):
        prompt = st.text_area(
            "Описание",
            placeholder="Например: сохрани планировку и ракурс; стены — тёплая терракота, "
            "кресла из зелёного бархата, латунные светильники, мягкий вечерний свет",
            help="Подробнее — лучше: стиль, материалы, цвета, свет, что оставить как есть.",
        )
        variants = st.slider("Вариантов", 1, MAX_VARIANTS, 1)
        now = st.checkbox("Сразу нарисовать через Codex", value=True)
        go = st.form_submit_button("Создать задание", type="primary")
    if go:
        try:
            source = resolve_source(project, doc_id, page_no) if doc_id else None
            idea = create_task(project, prompt, source=source, variants=variants)
            if now:
                _draw_with_status(project, idea["idea_id"])
            refresh_assistant_folder(project)
        except IdeaError as e:
            st.error(str(e))

    for idea in list_ideas(project):
        with st.container(border=True):
            src = idea.get("source")
            origin = f"правка {src['doc_id']} «{src['title']}», стр. {src['page_no']}" if src else "с нуля"
            state = "✅ готово" if idea["status"] == "done" else "⏳ ждёт рисования"
            st.markdown(f"**{idea['idea_id']}** · {origin} · {state} · {idea['created_at'][:16].replace('T', ' ')}")
            st.caption(f"«{idea['prompt']}»")
            pictures = ([("исходник", src["image"])] if src else []) + [
                (f"вариант {i}", path) for i, path in enumerate(idea["images"], start=1)
            ]
            if pictures:
                for column, (label, path) in zip(st.columns(len(pictures)), pictures):
                    column.image(str(project.root / path), caption=label, width="stretch")
            label = "Нарисовать через Codex" if idea["status"] == "pending" else "Нарисовать заново"
            if st.button(label, key=f"draw_{project.slug}_{idea['idea_id']}"):
                try:
                    _draw_with_status(project, idea["idea_id"])
                    refresh_assistant_folder(project)
                    st.rerun()
                except IdeaError as e:
                    st.error(str(e))


def _draw_with_status(project: Project, idea_id: str) -> None:
    with st.status(f"Codex рисует {idea_id}…", expanded=True) as box:
        result = draw(project, idea_id, progress=box.write)
        ok = all(i["images"] for i in result)
        box.update(label="Готово" if ok else "Codex не сохранил картинки", state="complete" if ok else "error")


# ---------- вкладка «Помощник» ----------


def assistant_tab(project: Project) -> None:
    st.caption(
        "Программа готовит папку проекта для ИИ-помощника (Claude Code; совместимо с Codex): "
        "указатель, паспорт, журнал решений и инструкции. Папка обновляется сама после разбора и правок. "
        "Сама программа чатами не управляет и сообщений не отправляет."
    )
    st.markdown("**Как начать консультацию**")
    st.markdown(
        "1. Откройте терминал и выполните команду ниже (или в VS Code: *Файл → Открыть папку…* "
        "→ эта папка → панель Claude Code).\n"
        "2. При первом запуске в этой папке Claude Code спросит, доверяете ли вы ей, — ответьте «да»: "
        "иначе помощник будет спрашивать разрешение на каждый поиск.\n"
        "3. Первое сообщение, например: *«Прочитай AGENTS.md и коротко расскажи, что есть в проекте»*.\n"
        "4. Решения, которые вы подтвердите в разговоре, помощник запишет в `DECISIONS.md`."
    )
    st.code(f'cd "{project.root}" && claude', language="bash")
    st.caption(
        "Документы готовятся на этом компьютере, но помощник работает с облачной моделью: "
        "фрагменты, которые он прочитает, попадают в её контекст."
    )

    edited = edited_by_human(project)
    if edited:
        st.warning(
            f"Эти файлы программы изменены вручную и не обновляются: {', '.join(edited)}. "
            "Свои заметки лучше вести в DECISIONS.md / OPEN_QUESTIONS.md."
        )
    left, mid, _ = st.columns([1, 1, 2])
    force = bool(edited) and left.checkbox("Перезаписать изменённые", key=f"force_{project.slug}")
    if mid.button("Обновить папку", key=f"build_{project.slug}"):
        report = build_assistant_folder(project, force=force)
        st.success(
            "Готово. "
            + (f"Обновлены: {', '.join(report.written)}. " if report.written else "Изменений нет. ")
            + (f"Построены разделы: {', '.join(report.sections_built)}." if report.sections_built else "")
        )
        for w in report.warnings:
            st.warning(w)
    if left.button("Открыть папку в Finder", key=f"finder_{project.slug}"):
        subprocess.run(["open", str(project.root)], check=False)

    for name in ("INDEX.md", "PROJECT.md", *HUMAN_OWNED, "AGENTS.md"):
        path = project.root / name
        if not path.is_file():
            continue
        who = "ведёт программа" if name in GENERATED else "ведут владелец и помощник"
        with st.expander(f"{name} — {who}"):
            st.markdown(path.read_text(encoding="utf-8"))


# ---------- страница ----------


def main() -> None:
    st.set_page_config(page_title="Apj — подготовка документов", page_icon="📄", layout="wide")
    project = sidebar()
    if project is None:
        st.title("Подготовка документов")
        st.info("Создайте первый проект в панели слева.")
        return
    st.title(project.load_context()["title"])
    st.caption(f"Папка проекта: `{project.root}`")
    context, documents, view, find, ideas, assistant = st.tabs(
        ["Контекст", "Документы", "Просмотр", "Поиск", "Идеи", "Помощник"]
    )
    with context:
        context_tab(project)
    with documents:
        documents_tab(project)
    with view:
        view_tab(project)
    with find:
        search_tab(project)
    with ideas:
        ideas_tab(project)
    with assistant:
        assistant_tab(project)


main()
