"""Поиск по разделам проекта: короткие фрагменты с источником.

Без базы данных и моделей: разделов в проекте сотни, их быстрее прочитать с диска при каждом запросе.
Слова сравниваются после нормализации:
  - нижний регистр, ё -> е, «18,5» = «18.5»; шифры из букв и цифр («К3К1», «2700K») — одно слово;
  - окончания отрезаются (snowball): «ванной» = «ванна», «радиаторов» = «радиатор»;
  - OCR путает похожие русские и латинские буквы («2700 K» -> «2700 К»): в словах с кириллицей
    и в обозначениях из 1–2 букв латинские двойники заменяются русскими — и в запросе, и в тексте.

Ранжирование — BM25 по тексту раздела + бонусы за совпадение в заголовке, названии листа
и подписях владельца (название и назначение документа) + бонус за точную фразу.
"""

import re
from dataclasses import dataclass, field
from math import log

import snowballstemmer

from apj.sections import PICTURE_PLACEHOLDER, load_sections
from apj.storage import STATUS_LABELS, Project

DEFAULT_LIMIT = 5
MAX_LIMIT = 20
SNIPPET_CHARS = 500
MAX_SNIPPET_CHARS = 2000

# числа с дробной частью («18,5») — одним словом; иначе буквы и цифры подряд («К3К1», «2700K») — одним словом
_TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)+(?![^\W_])|[^\W_]+", re.UNICODE)
_CYRILLIC_RE = re.compile(r"[а-я]")
_HOMOGLYPHS = str.maketrans("aceopxykmthb", "асеорхукмтнв")  # латиница -> похожая кириллица
_SUPERSCRIPTS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_RU = snowballstemmer.stemmer("russian")
_EN = snowballstemmer.stemmer("english")


def _norm_word(word: str) -> str:
    w = word.lower().replace("ё", "е").translate(_SUPERSCRIPTS)  # «м²» = «м2» (так читает OCR)
    if any(ch.isdigit() for ch in w):  # число или шифр: без окончаний, латинские двойники -> кириллица
        return w.replace(",", ".").translate(_HOMOGLYPHS)
    if _CYRILLIC_RE.search(w) or len(w) <= 2:
        w = w.translate(_HOMOGLYPHS)
    if _CYRILLIC_RE.search(w):
        return _RU.stemWord(w)
    return _EN.stemWord(w)


def tokens_with_spans(text: str) -> list[tuple[str, int, int]]:
    return [(_norm_word(m.group()), m.start(), m.end()) for m in _TOKEN_RE.finditer(text)]


def tokenize(text: str) -> list[str]:
    return [t for t, _s, _e in tokens_with_spans(text)]


@dataclass
class Hit:
    section: dict
    doc: dict
    ver: dict
    is_current: bool
    score: float
    snippet: str
    matched: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    query: str
    hits: list[Hit]
    total: int
    skip: int
    history: bool


# ---------- корпус ----------


@dataclass
class _Entry:
    section: dict
    doc: dict
    ver: dict
    is_current: bool
    body: str
    body_tokens: list[str]
    heading_tokens: set
    meta_tokens: set


def _section_body(project: Project, section: dict) -> str:
    text = (project.root / section["path"]).read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not line.startswith(">")]
    return "\n".join(lines).strip()


def _corpus(project: Project, history: bool, doc_id: str | None) -> list[_Entry]:
    entries = []
    for doc in project.load_manifest()["documents"]:
        if doc_id and doc["doc_id"] != doc_id:
            continue
        doc_meta = " ".join([doc["title"], doc.get("purpose", ""), doc["doc_id"]])
        for ver in doc["versions"]:
            is_current = ver["version"] == doc["current_version"]
            if (not history and not is_current) or ver["processing"]["state"] != "done":
                continue
            sections = load_sections(project.root, ver) or []
            for s in sections:
                body = _section_body(project, s) if s["chars"] else ""
                heading = " ".join(filter(None, [s.get("heading"), s.get("sheet_title_guess")]))
                entries.append(
                    _Entry(
                        section=s,
                        doc=doc,
                        ver=ver,
                        is_current=is_current,
                        body=body,
                        body_tokens=tokenize(body),
                        heading_tokens=set(tokenize(heading)),
                        meta_tokens=set(tokenize(doc_meta + " " + ver.get("note", ""))),
                    )
                )
    return entries


# ---------- поиск ----------


def search(
    project: Project,
    query: str,
    limit: int = DEFAULT_LIMIT,
    skip: int = 0,
    history: bool = False,
    doc_id: str | None = None,
    snippet_chars: int = SNIPPET_CHARS,
) -> SearchResult:
    """history=False — только актуальные версии; doc_id — искать в одном документе."""
    limit = max(1, min(limit, MAX_LIMIT))
    snippet_chars = max(100, min(snippet_chars, MAX_SNIPPET_CHARS))
    terms = list(dict.fromkeys(tokenize(query)))  # без повторов, порядок сохраняем
    if not terms:
        return SearchResult(query, [], 0, skip, history)

    entries = _corpus(project, history, doc_id)
    n = len(entries) or 1
    avg_len = sum(len(e.body_tokens) for e in entries) / n or 1
    df = {t: sum(1 for e in entries if t in e.body_tokens or t in e.heading_tokens) for t in terms}
    phrase = tokenize(query)

    scored = []
    for e in entries:
        score, matched = 0.0, []
        for t in terms:
            idf = log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            tf = e.body_tokens.count(t)
            part = 0.0
            if tf:  # BM25
                k1, b = 1.2, 0.75
                part += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(e.body_tokens) / avg_len))
            if t in e.heading_tokens:
                part += 2.0 * idf
            if t in e.meta_tokens:
                part += 1.0 * idf
            if part:
                matched.append(t)
                score += part
        if not matched:
            continue
        score *= (len(matched) / len(terms)) ** 2  # все слова запроса важнее, чем одно много раз
        if len(phrase) > 1 and _contains_phrase(e.body_tokens, phrase):
            score *= 1.5
        scored.append((score, e, matched))

    # лучшие сверху; при равенстве — актуальная версия, затем порядок в документе
    scored.sort(key=lambda x: (-x[0], not x[1].is_current, x[1].section["section_id"]))
    hits = [
        Hit(e.section, e.doc, e.ver, e.is_current, round(score, 2), _snippet(e.body, terms, snippet_chars), matched)
        for score, e, matched in scored[skip : skip + limit]
    ]
    return SearchResult(query, hits, len(scored), skip, history)


def _contains_phrase(tokens: list[str], phrase: list[str]) -> bool:
    k = len(phrase)
    return any(tokens[i : i + k] == phrase for i in range(len(tokens) - k + 1))


def _snippet(body: str, terms: list[str], limit: int) -> str:
    """Окно текста с наибольшим числом совпадений, расширенное до целых строк.

    Если окно внутри таблицы — добавляется строка заголовков этой таблицы (единицы измерения!).
    """
    if not body:
        return ""
    positions = [s for t, s, _e in tokens_with_spans(body) if t in terms]
    if len(body) <= limit:
        return _compact(body)
    best_start = 0
    if positions:
        best_count = -1
        for p in positions:
            count = sum(1 for q in positions if p <= q < p + limit)
            if count > best_count:
                best_start, best_count = p, count
        best_start = max(0, best_start - limit // 5)  # немного контекста до первого совпадения
    start = body.rfind("\n", 0, best_start) + 1
    end = body.find("\n", min(len(body), start + limit))
    end = len(body) if end == -1 else end
    text = body[start:end].strip()

    lines = body[:start].splitlines()
    if text.startswith("|") and lines and lines[-1].startswith("|"):
        # найти начало таблицы, в которую попало окно: первые две строки — заголовок и разделитель
        i = len(lines) - 1
        while i > 0 and lines[i - 1].startswith("|"):
            i -= 1
        header = lines[i : i + 2]
        if len(header) == 2 and not text.startswith(header[0]):
            text = "\n".join(header) + "\n" + text
    prefix = "…\n" if start > 0 else ""
    suffix = "\n…" if end < len(body) else ""
    return _compact(prefix + text + suffix)


SHORT_LINE = 40


def _compact(text: str) -> str:
    """Подписи чертежа — каждая отдельным абзацем; подряд идущие короткие строки склеиваем через « · ».

    Строки таблиц и длинные абзацы не трогаем.
    """
    out: list[str] = []
    run: list[str] = []
    for line in text.replace(PICTURE_PLACEHOLDER, "").splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) < SHORT_LINE and not line.startswith(("|", "#")):
            run.append(line)
            continue
        if run:
            out.append(" · ".join(run))
            run = []
        out.append(line)
    if run:
        out.append(" · ".join(run))
    return "\n".join(out)


# ---------- вывод ----------


def source_line(hit: Hit) -> str:
    s = hit.section
    page = f"стр. {s['page_no']}"
    if s.get("pdf_page_label"):
        page += f" (метка PDF {s['pdf_page_label']})"
    title = s.get("heading") or (f"лист (догадка): {s['sheet_title_guess']}" if s.get("sheet_title_guess") else "")
    star = " ⭐" if hit.is_current else " (не актуальная версия)"
    return (
        f"[{hit.doc['doc_id']} v{hit.ver['version']}, {page}, {s['section_id']}]{star}"
        + (f" · {title}" if title else "")
    )


def format_result(result: SearchResult, project_arg: str = ".") -> str:
    scope = "все версии" if result.history else "только актуальные версии"
    if not result.hits:
        if result.total and result.skip:
            return f"Результатов больше нет (всего {result.total})."
        return (
            f"По запросу «{result.query}» ничего не найдено ({scope}).\n"
            "Попробуйте другие слова или синонимы; --history — искать и в прежних версиях. "
            "Страницы без текста (чертежи, визуализации) ищите по названиям листов в INDEX.md и по изображениям."
        )
    first, last = result.skip + 1, result.skip + len(result.hits)
    out = [f"Найдено разделов: {result.total} (показаны {first}–{last}) · запрос «{result.query}» · {scope}", ""]
    for i, hit in enumerate(result.hits, start=first):
        s = hit.section
        status = STATUS_LABELS.get(hit.ver["status"], hit.ver["status"])
        out.append(f"{i}. {source_line(hit)}")
        out.append(f"   Документ: «{hit.doc['title']}» ({status}) · раздел целиком: {s['path']}")
        if hit.snippet:
            out += ["", _indent(hit.snippet), ""]
        else:
            note = "текста нет" if not s["chars"] else "совпадение в заголовке/подписях"
            out.append(f"   ({note}; изображение: {s['image']})")
            out.append("")
    if result.total > last:
        quoted = result.query.replace('"', '\\"')
        hist = " --history" if result.history else ""
        out.append(f'Ещё результаты: apj search {project_arg} "{quoted}" --skip {last}{hist}')
    return "\n".join(out).rstrip() + "\n"


def _indent(text: str) -> str:
    return "\n".join("   " + line for line in text.splitlines())


def as_json(result: SearchResult) -> dict:
    return {
        "query": result.query,
        "total": result.total,
        "skip": result.skip,
        "history": result.history,
        "hits": [
            {
                "source": source_line(h),
                "section_id": h.section["section_id"],
                "doc_id": h.doc["doc_id"],
                "version": h.ver["version"],
                "is_current": h.is_current,
                "page_no": h.section["page_no"],
                "pdf_page_label": h.section.get("pdf_page_label"),
                "path": h.section["path"],
                "image": h.section["image"],
                "score": h.score,
                "snippet": h.snippet,
            }
            for h in result.hits
        ],
    }

