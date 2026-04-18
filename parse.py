#!/usr/bin/env python3
"""
Claude data export parser.

Reads an Anthropic `data-*` export (conversations.json + projects.json)
and lays it out as an Obsidian-friendly Markdown tree:

  <OUT>/Projects/<project name>/
      _meta.md            — project description, prompt template, doc index
      <doc>.md            — every project document
      <YYYY-MM-DD> <title>.md — conversations attributed to this project
  <OUT>/Chats/<topic>/
      <YYYY-MM-DD> <title>.md — conversations not attributed to any project,
                                grouped by a simple keyword classifier

Attribution to projects uses two signals:
  1. `attachments[*].file_name` in chat messages matching a project doc's
     `filename` (strong — 2 points; stronger with content head match)
  2. Distinctive keywords derived from each project's name and doc filenames
     appearing in the conversation title or first human message (medium)

Conversations with no signal fall through to the topic classifier.

Usage:
    python3 parse.py --src DATA_DIR --out OUT_DIR
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

try:
    import ijson  # type: ignore
except ImportError:
    sys.exit("pip install ijson")


# ---------- topic classifier for non-project chats ----------

TOPIC_RULES: list[tuple[str, list[str]]] = [
    ("Футболка-Сага", [
        "футболка-саг", "футболка саг", "футболке саг", "футболке-саг",
        "футболки-саг", "футболки саг", "футболку-саг", "футболку саг",
        "futbolka saga", "futbolka-saga", "futbolka_saga",
        "буддаин", "обнимашек", "обнимашки", "валдбериз",
        "эола", "эолой", "эоле",
    ]),
    ("Авторство", [
        "грилмэн", "трилмэн", "грилман", "трилман",
        "пассажирский люкс", "полтергейст", 'реанимация «д»',
        'реанимация "д"', "реанимация д.", "реанимация д ",
        "эскиза", "эскиз ", "эскизу", 'эскиза "',
        "рассказ ", "рассказа ", "новелла", "фрагмент повести",
        "ридер + моник", "моника ", "мольс",
    ]),
    ("Storymaker", [
        "storymaker", "сторимейкер", "стори мейкер", "stori maker",
        "storytech", "storymak", "storymaker.tech", "storymaker-web",
        "storymaker-miniapp", "storymaker tv", "storymaker-tv",
        "сторимейк",
        "чат-истор", "чат истор", "chat story", "chat-story",
        "chat med story", "chatmed",
        "psycho-case", "psycho case", "психокейс",
    ]),
    ("Предпринимательский-путь", [
        "entrepreneurial journey", "entrepreneur", "entrepreneurship",
        "structuring the entrepreneurial",
        "предпринимател", "предпринимательск",
        "кофаундер", "co-founder", "cofounder", "co founder",
        "основател стартап", "основателю стартап", "основатель стартап",
        "стартап", "startup", "startup founder",
        "tpf methodology", "tpf-методолог", "методологи tpf",
        "tpf-", "tpf ",
        "инвестор", "investor", "питч стартап", "startup pitch",
        "lean startup", "джобс ту би дан", "pivoting", "пивот",
        "bootstrap", "бутстрап",
    ]),
    ("TPM", [
        "tpm", "technical project manager", "technical manager",
        "technical founder", "technical product manager",
        "технический проект-менеджер", "технический project manager",
        "технический продакт-менеджер", "технический менеджер",
        "технически проект-менеджер",
        "developers as a manager", "empowering developers",
        "engineering manager", "managing technical",
        "технический долг", "technical debt",
        "уставший просветленный", "просветлённого tpm", "просветленного tpm",
        "from coder to chaos", "chaos manager",
        "powerless king", "tragicomedy of the technical",
        "influence without authority", "без полномочий",
    ]),
    ("Lamoda-API-и-доставка", [
        "lamoda", "ламода", "селлер", "seller", "продавц", "партнер",
        "поставщик", "маркетплейс", "интегратор", "ростелеком",
        "rendez", "ренде-ву", "т-шоппинг", "tshopping", "т-банк",
        "сугробов", "валер", "настя", "маш",
        "gate manag", "gate-manag", "twh", " wms", "mywms",
        "seller gateway", "partner gateway", "seller-gateway",
        "поставк", "бронь", "брониров", "слот", "ворот",
        "склад", "пвз", " сц ", " сц,", " сц:", "распределительн",
        "сортировочн", "лимитатор", "лимита", "capacity",
        "фулфил", "fulfillment", "fbo", "fbs", "1p ", " 3p ",
        "онбординг", "возврат", "утилизац", "маркиров", "crm",
        "ls api", "seller api", "lamoda api", "api спек", "api-спек",
        "openapi", "yaml", "swagger", "postman", "endpoint",
        "dev-портал", "dev portal", "документаци api",
        "документаци апи", "спека", "api-метод", "ррц",
        "акции", "акций", "цен ", " цен", "lognet",
        "документаци", "brd", "спецификац", "интеграц",
        " api ", " апи ", "api-", "апи-",
    ]),
    ("Мини-аппы-общее", [
        "мини-апп", "mini-app", "мини апп", "miniapp", "mini app",
        "telegram mini", "telegram-мини",
        "послеродов", "patientstor", "patient stor",
        "diagnostic-training", "диагностик",
    ]),
    ("Медицина-и-здоровье", [
        "врач", "доктор", "медицин", "пациент", "диагноз", "симптом",
        "сбер здоров", "сберздоров", "буду ", "доказательн",
        "депресси", "сердц", "шум на проекции", "экг", "узи", "клиник",
        "препарат", "лекарств", "терапи", "психиатр", "психолог",
        "эзонофил", "алерг", "аллерг", "анализ крови", "ибупрофен",
        "парацетамол", "антибиотик", "уролог", "инсульт", "суицид",
        "осаго", "страхов",
    ]),
    ("Книги-сценарии-тексты", [
        "рецензи", "книг", " роман", "сценари", "повест",
        "психороман", "пьес", "литератур", "поэм", " стих",
        "das system", "ольсберг", "персонаж", "сага ", "притч",
        "тригикоме", "трагиком", "three synks", "синкс",
        "каир", "ковалевск", "popmart", "pop mart",
    ]),
    ("Карьера-и-управление", [
        "собеседован", "интервью", "резюме",
        "hr ", "найм", "hiring", "roadmap", "роудмап", "роадмап",
        "okr", "kpi", "ментор", "mentor",
        "team lead", "тимлид", "руковод", "лидерств", "leadership",
        "linkedin", "recruiter", "рекрутер", "рекрутинг",
        "фасилитац", "фидбек", "feedback",
        "agile", "scrum", "retro", "ретро",
    ]),
    ("Код-и-рефакторинг", [
        "рефакторинг", "refactor", "commanddispatcher", "uploadscenario",
        "code review", "ревью код", "bug", "баг ", "exception",
        "unit test", "юнит-тест", "c#", " .net", "dotnet", " python",
        "javascript", "typescript", "react", " sql ", "regex", "regexp",
        " git ", " docker", "kubernetes", "k8s", "cosmos", "cosmosdb",
        "cosmos db", "postgres", "postgresql", "mysql", "mongodb",
        "azure", "amazon web", " aws ",
        "google apps script", "apps script", " gas ", " gas\n", "gas-",
        "google sheets", "google spreadsheet", "google docs",
        "mermaid", "диаграмм", "json", "yaml", "xml ", "html",
        " css ", "bash", "shell", "скрипт", "function error",
        "power bi", "powerbi", "datamine",
    ]),
    ("AI-и-инструменты", [
        "claude", "chatgpt", "gpt-4", "gpt4", " llm", "промпт", "prompt",
        "нейросет", "midjourney", "stable diffusion", "embedding",
        "speechkit", "yandex cloud", "яндекс облак", "yandex gpt",
        "yandex funtech", "ai-агент", "ai агент", "ai-ассистент",
        "ии-ассистент", "ии-агент", "ai-generated", "ai generated",
        "avatar gener", "generat",
    ]),
    ("Видео-и-дизайн", [
        "видео", "монтаж", "after effects", "premiere", "figma",
        "дизайн", "обложк", "постер", "иллюстрац", " арт ",
        "рисун", "логотип", "брендбук", "canva",
        "презентац", "presentation", "oil painting", "portrait",
    ]),
    ("Бизнес-и-продукт", [
        "бизнес-модел", "юнит-экономик", "выручк",
        "jobs to be done", "jtbd", "customer", " маркет", "конкурент",
        "penetration pric", "pricing", "ценообраз", "seo",
        "compound interest", "сложный процент",
        "inventory", "wpi", "seasonality", "сезонност", "продукт-менеджер",
    ]),
    ("Английский-и-языки", [
        "ielts", "speaking practice", "speaking class", "english",
        "tongue twister", "скороговорк", "pronunciation",
        "произнош", "перевод", "translation", "немецкий",
        "германи", "китайск", "шанха", "америк",
    ]),
    ("Соцсети-и-контент", [
        "facebook", "telegram advertis", "реклам", "advertisement",
        "подкаст", "podcast", " пост ", "посты", "поста ",
        "social media", "соцсет", "канал ", "блогер", "блог ",
        "контент", "content strategy", "контент-стратег",
        "дзюб", "dzyuba",
    ]),
    ("Личное-и-быт", [
        "iphone", "ipad", "apple watch", "macbook", " mac ",
        "семь", " брат", "жен", "дочк", " сын", "родител",
        "новый год", "новогодн", "день рожден", "birthday",
        "shabbat", "шаббат", "праздник", "подарок",
        "календар", "family", "молитв",
        "zipper", "молни", "карман", "купить",
    ]),
    ("Философия-и-психология", [
        "смысл жизн", "экзистенциальн", "философ", "religion",
        "религ", "marxism", "маркс", "просвещен", "enlightenment",
        "empower", "codepend", "созависим", "мотивац",
        "уверенност", "ценност", "values", "самооценк",
        "burnout", "выгоран", "парадокс", "critique",
        "bricolage", "bridg",
    ]),
]

# Project names that are too generic for keyword matching.
# Conversations are never assigned to these via keyword — only via
# attachments (which is a strong signal).
PROJECT_KEYWORD_BLACKLIST = {
    "Delete", "T", "Gett", "Автор", "How to use Claude", "Хакатон",
    "SpeechKit", "TPM Posts",
}


# ---------- helpers ----------

def slugify(name: str, fallback: str = "untitled") -> str:
    if not name or not name.strip():
        return fallback
    s = name.strip()
    s = re.sub(r'[\\/:*?"<>|]', "-", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:120] or fallback


def fm(d: dict) -> str:
    lines = ["---"]
    for k, v in d.items():
        if v is None or v == "":
            continue
        s = str(v)
        if "\n" in s or ":" in s or '"' in s:
            s2 = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
            lines.append(f'{k}: "{s2}"')
        else:
            lines.append(f"{k}: {s}")
    lines.append("---")
    return "\n".join(lines) + "\n\n"


def fmt_msg_text(msg: dict) -> str:
    parts: list[str] = []
    content = msg.get("content")
    if isinstance(content, list):
        for c in content:
            if not isinstance(c, dict):
                continue
            ctype = c.get("type")
            if ctype == "text" and c.get("text"):
                parts.append(c["text"])
            elif ctype == "thinking":
                continue
            elif ctype == "tool_use":
                parts.append(f"[tool_use: {c.get('name','?')}]")
            elif ctype == "tool_result":
                tr = c.get("content") or ""
                if isinstance(tr, list):
                    tr = "\n".join(
                        x.get("text", "") for x in tr if isinstance(x, dict)
                    )
                parts.append(f"[tool_result]\n{tr}")
            elif c.get("text"):
                parts.append(c["text"])
    if not parts and msg.get("text"):
        parts.append(msg["text"])
    return "\n\n".join(parts).strip()


# слова, которые встречаются сами по себе в куче контекстов и не могут
# служить дискриминантом проекта
COMMON_WORD_STOPLIST = {
    "yandex", "яндекс", "google", "гугл", "telegram", "telegram,",
    "telegram.", "телеграм", "lamoda", "ламода", "claude", "gpt", "apple",
    "проект", "проекта", "делаем", "новый", "старый", "обучающие", "кейс",
    "кейсы", "рефакторинг", "сценарий", "развитие", "масштабирование",
    "продюссирование", "обучение", "апдейт", "обновление", "создаем",
    "роадмап", "роудмап", "storymaker", "сторимейкер", "мини-апп",
    "миниапп", "мини", "апп", "новости", "новость", "интерфейс",
    "документация", "документаци", "структур", "структур.",
    "structuring", "journey",  # these are weak when standalone
    "update", "updating",
}


def extract_project_keywords(project_name: str, doc_filenames: list[str]) -> list[str]:
    """Derive distinctive lowercase keywords for a project.

    Strategy:
      - Full lowercase project name as phrase (if it has >=2 words and >=8 chars).
      - Individual tokens only if >=6 chars and not in a stoplist.
      - Document filename stems if they are specific (>=8 chars, not generic tech).
    """
    kws: set[str] = set()
    name_low = project_name.lower().strip()
    words = [w for w in re.split(r"[\s\-_/]+", name_low) if w]

    if len(words) >= 2 and len(name_low) >= 8:
        kws.add(name_low)

    for tok in words:
        if len(tok) >= 6 and tok not in COMMON_WORD_STOPLIST:
            kws.add(tok)

    generic_docs = {
        "package.json", "tsconfig.json", "tailwind.config.ts",
        "tailwind.config.js", "app.css", "app.js", "index.js",
        "index.css", ".eslintrc.json", "setuptests.js", "reportwebvitals.js",
        "materials.js", "utils.js", "mockmaterials.js", "readme.md",
        "logo.svg", "favicon.ico",
    }
    for fn in doc_filenames:
        fn_low = fn.lower()
        stem = fn_low.rsplit(".", 1)[0] if "." in fn_low else fn_low
        if fn_low in generic_docs or stem in generic_docs:
            continue
        # skip doc filenames with generic stems like "app", "index"
        stem_clean = re.sub(r"[_\-]", " ", stem)
        if len(stem_clean) >= 10:
            kws.add(stem_clean)
    return sorted(kws)


def dedupe_project_keywords(
    project_kws: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Drop keywords that appear in more than one project — they lose meaning."""
    freq: Counter = Counter()
    for kws in project_kws.values():
        for kw in kws:
            freq[kw] += 1
    result: dict[str, list[str]] = {}
    for puid, kws in project_kws.items():
        result[puid] = [kw for kw in kws if freq[kw] == 1]
    return result


def classify_topic(name: str, first_msg: str) -> str:
    text = ((name or "") + " " + (first_msg or "")).lower()
    for folder, kws in TOPIC_RULES:
        for kw in kws:
            if kw in text:
                return folder
    return "Разное"


# ---------- main ----------

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="data dir with projects.json + conversations.json")
    ap.add_argument("--out", required=True, help="output vault dir")
    args = ap.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    projects_file = src / "projects.json"
    conversations_file = src / "conversations.json"
    for f in (projects_file, conversations_file):
        if not f.exists():
            sys.exit(f"missing: {f}")

    with projects_file.open() as f:
        projects = json.load(f)

    # --- write project folders with _meta.md and docs ---
    projects_out = out / "Projects"
    projects_out.mkdir(parents=True, exist_ok=True)

    project_by_uuid: dict[str, dict] = {p["uuid"]: p for p in projects}
    project_folder: dict[str, Path] = {}
    used_folder_names: dict[str, int] = {}
    for p in projects:
        base = slugify(p.get("name") or "untitled")
        idx = used_folder_names.get(base, 0)
        folder = base if idx == 0 else f"{base} ({idx+1})"
        used_folder_names[base] = idx + 1
        pdir = projects_out / folder
        pdir.mkdir(parents=True, exist_ok=True)
        project_folder[p["uuid"]] = pdir

        docs = p.get("docs") or []
        meta = {
            "title": p.get("name"),
            "type": "project",
            "created": p.get("created_at"),
            "updated": p.get("updated_at"),
            "is_private": p.get("is_private"),
        }
        body = fm(meta) + f'# {p.get("name") or "Без названия"}\n\n'
        if p.get("description"):
            body += f"## Описание\n\n{p['description']}\n\n"
        if p.get("prompt_template"):
            body += f"## Промпт-шаблон\n\n{p['prompt_template']}\n\n"
        if docs:
            body += f"## Документы ({len(docs)})\n\n"
            for d in docs:
                stem = (d.get("filename") or "doc").rsplit(".", 1)[0]
                body += f"- [[{slugify(stem,'doc')}]]\n"
        (pdir / "_meta.md").write_text(body, encoding="utf-8")

        used_doc: dict[str, int] = {}
        for d in docs:
            fn = d.get("filename") or "untitled"
            stem = fn.rsplit(".", 1)[0] if "." in fn else fn
            safe = slugify(stem, "doc")
            j = used_doc.get(safe, 0)
            if j:
                safe = f"{safe} ({j+1})"
            used_doc[slugify(stem, 'doc')] = j + 1
            dmeta = {
                "title": fn,
                "type": "project-doc",
                "project": p.get("name"),
                "created": d.get("created_at"),
            }
            content = d.get("content") or ""
            out_text = fm(dmeta) + f"# {fn}\n\n" + content
            if not out_text.endswith("\n"):
                out_text += "\n"
            (pdir / f"{safe}.md").write_text(out_text, encoding="utf-8")

    # --- build attribution indexes ---
    # (a) filename -> [(project_uuid, content_head)]
    fname_idx: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for p in projects:
        for d in (p.get("docs") or []):
            fn = (d.get("filename") or "").strip()
            if fn:
                head = (d.get("content") or "")[:300].strip()
                fname_idx[fn].append((p["uuid"], head))

    # (b) project keywords — common words filtered, phrases preferred
    project_keywords: dict[str, list[str]] = {}
    for p in projects:
        if p["name"] in PROJECT_KEYWORD_BLACKLIST:
            project_keywords[p["uuid"]] = []
            continue
        fnames = [d.get("filename", "") for d in (p.get("docs") or [])]
        project_keywords[p["uuid"]] = extract_project_keywords(p["name"], fnames)

    # --- iterate conversations, attribute, write markdown ---
    chats_out = out / "Chats"
    chats_out.mkdir(parents=True, exist_ok=True)

    used_names: dict[tuple[str, str], int] = {}
    topic_counts: Counter = Counter()
    project_counts: Counter = Counter()
    empty = 0
    total = 0

    with conversations_file.open("rb") as f:
        parser = ijson.items(f, "item")
        for conv in parser:
            total += 1
            msgs = conv.get("chat_messages") or []
            name = (conv.get("name") or "").strip()
            if not msgs:
                empty += 1
                continue

            # collect first user message + full text blob for matching
            first_user_msg = ""
            blob_parts: list[str] = [name.lower()]
            for m in msgs:
                if m.get("sender") == "human" and not first_user_msg:
                    first_user_msg = fmt_msg_text(m)[:500]
                txt = fmt_msg_text(m)
                if txt:
                    blob_parts.append(txt.lower()[:2000])
            blob = " ".join(blob_parts)

            # attribution: attachments -> strong score
            scores: Counter = Counter()
            for m in msgs:
                for a in (m.get("attachments") or []):
                    if not isinstance(a, dict):
                        continue
                    fn = (a.get("file_name") or "").strip()
                    extracted = (a.get("extracted_content") or "")[:300].strip()
                    if fn in fname_idx:
                        cands = fname_idx[fn]
                        if len(cands) == 1:
                            scores[cands[0][0]] += 5
                        else:
                            matched = None
                            for puid, head in cands:
                                if head and extracted and (
                                    head[:150] == extracted[:150] or head[:80] in extracted
                                ):
                                    matched = puid
                                    break
                            if matched:
                                scores[matched] += 6
                            else:
                                for puid, _ in cands:
                                    scores[puid] += 1
                for a in (m.get("files") or []):
                    if not isinstance(a, dict):
                        continue
                    fn = (a.get("file_name") or "").strip()
                    if fn in fname_idx:
                        cands = fname_idx[fn]
                        if len(cands) == 1:
                            scores[cands[0][0]] += 2

            # attribution: project keywords in conv title / first message
            title_and_first = (name.lower() + " " + first_user_msg.lower())
            for puid, kws in project_keywords.items():
                for kw in kws:
                    if kw in title_and_first:
                        scores[puid] += 3
                    elif kw in blob:
                        scores[puid] += 1

            # pick project
            project_uuid = None
            if scores:
                top = scores.most_common(1)[0]
                if top[1] >= 3:  # threshold
                    project_uuid = top[0]

            # decide destination
            created = conv.get("created_at") or ""
            date_prefix = created[:10] if created else ""
            title = name or (first_user_msg.split("\n")[0] or "Без названия")[:80]
            safe = slugify(title, "chat")
            base_fn = f"{date_prefix} {safe}".strip() if date_prefix else safe

            if project_uuid is not None:
                dest = project_folder[project_uuid]
                project_counts[project_by_uuid[project_uuid]["name"]] += 1
                key = (str(dest), base_fn)
            else:
                topic = classify_topic(name, first_user_msg)
                topic_counts[topic] += 1
                dest = chats_out / topic
                dest.mkdir(parents=True, exist_ok=True)
                key = (topic, base_fn)

            n = used_names.get(key, 0)
            fname = base_fn if n == 0 else f"{base_fn} ({n+1})"
            used_names[key] = n + 1

            meta = {
                "title": title,
                "type": "chat",
                "created": conv.get("created_at"),
                "updated": conv.get("updated_at"),
                "messages": len(msgs),
            }
            if project_uuid is not None:
                meta["project"] = project_by_uuid[project_uuid]["name"]

            body = fm(meta) + f"# {title}\n\n"
            for m in msgs:
                label = "Вопрос" if m.get("sender") == "human" else "Ответ"
                text = fmt_msg_text(m)
                if not text:
                    continue
                ts = (m.get("created_at") or "")[:19].replace("T", " ")
                header = f"## {label}"
                if ts:
                    header += f" — {ts}"
                body += header + "\n\n" + text + "\n\n"

            (dest / f"{fname}.md").write_text(body, encoding="utf-8")

    print(f"Total: {total}, empty (skipped): {empty}, written: {total - empty}")
    print(f"\nAttributed to projects: {sum(project_counts.values())}")
    for k, v in project_counts.most_common():
        print(f"  {k}: {v}")
    print(f"\nTopic folders: {sum(topic_counts.values())}")
    for k, v in topic_counts.most_common():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
