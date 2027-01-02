"""Архив ушедших тем: записи тем, итоги, топ каждого дня, строки поиска (ветка arhiv, на сайте — /arhiv/)."""
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from vestomat import stories
from vestomat.themes.model import STEPS
from vestomat.themes.state import ARHIV_DIR, FORGET, LOCAL_TZ, ROOT, _when, headline_of, page_stories, typical_of

# Архив тем (с 07.12): ссылка на тему вечная. Страница темы есть, только пока тема в топе (SHOW_TOP), а через FORGET
# без новостей тема уходит из состояния. Поэтому у каждой темы, побывавшей в топе (state["paged"]), есть запись
# /arhiv/t/<адрес>.json: пока тема жива — из состояния каждую сборку (в site, не в ветку), а когда уходит — замороженная,
# с итогом от модели, в ветке arhiv (в сборке — папка ARHIV_DIR, коммитит её build.yml). Тема, влитая в другую, —
# запись-перенаправление {"to": куда}. 404.html со старого /ru/plot/<адрес>/ ведёт на ту же тему: страница темы, если
# она снова в топе, иначе — архивная страница /ru/arhiv/tema/#<адрес>. Топ каждого дня — в ветке, dni/<день>.json,
# страницы дней — /ru/arhiv/<день>/. У темы, о которой писало много изданий, с 02.01 по старому адресу остаётся своя
# страница (past_pages.py), 404.html — для остальных. Адрес архивной темы новой теме не достаётся (name_slugs).
# Хранится только JSON: страницы тем целиком — 12–25 ГБ в год, больше лимита GitHub Pages (1 ГБ); JSON — 100–200 МБ
ARHIV_SITE = ROOT / "site" / "arhiv"
ARHIV_NEWS = 24  # сколько заголовков темы видит модель для итога: половина равномерно по времени, половина типичных
SUMMARY_PROMPT = """Ты пишешь итог темы для архива агрегатора новостей о Сербии. Тема ушла из новостей; читатель откроет её через недели или месяцы и должен за десять секунд понять, что было.
Вход — JSON: theme — название темы по-русски, from и to — даты первой и последней новости, count — сколько было новостей, news — заголовки и пересказы новостей темы по-русски (часть — самые типичные, часть — равномерно по времени, по порядку).
Верни:
- ru — итог по-русски, 1–2 предложения: что произошло и чем кончилось или на чём остановилось к последней новости. Только то, что есть в новостях: без оценок, догадок и общих слов («вызвало широкий резонанс»). Даты — только если они важны для сути. О самих новостях не пиши («новости темы на этом заканчиваются», «подробностей в новостях нет»): чем кончилось, неизвестно — закончи последним известным фактом;
- sr — тот же итог по-сербски, латиницей;
- title_sr — название темы по-сербски, латиницей: точный перевод theme. Имена — в сербском написании (Vučić, Čupić, REM)."""
SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"ru": {"type": "string"}, "sr": {"type": "string"}, "title_sr": {"type": "string"}},
    "required": ["ru", "sr", "title_sr"],
    "additionalProperties": False,
}


def _arhiv_write(path: Path, data: dict | list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")


def arhiv_key(state: dict, sid: str) -> str:
    """Адрес темы: слово (state["slugs"] или запомненное в paged), пока его нет — sNNN."""
    return state.get("slugs", {}).get(sid) or state.get("paged", {}).get(sid, {}).get("slug") or sid


def theme_record(state: dict, sid: str) -> dict:
    """Запись темы для архива: названия, даты, дни в топе и новости [время, издание, раздел, по-русски, оригинал, адрес]
    по времени. Компактно: у большой темы — тысячи новостей."""
    story, p = state["stories"][sid], state.get("paged", {}).get(sid, {})
    urls = sorted(story["urls"], key=lambda u: (_when(state, u), state["items"][u]["n"]))
    news = [[_when(state, u), state["items"][u]["source"], state["items"][u]["section"], state["items"][u]["title"],
             state["items"][u].get("orig") or "", u] for u in urls]
    return {"sid": sid, "slug": arhiv_key(state, sid), "ru": state.get("names", {}).get(sid) or p.get("ru") or "",
            "sr": p.get("sr") or "", "created": story["created"], "updated": story["updated"],
            "days": p.get("days", []), "news": news}


def remember_paged(state: dict, vectors: dict, now: str) -> None:
    """Темы страницы — в state["paged"]: адрес, названия на двух языках (сербское есть только у тем страницы, sr_heads)
    и дни, в которые тема была в топе. Каждую сборку, после name_slugs."""
    paged = state.setdefault("paged", {})
    day = datetime.fromisoformat(now).astimezone(LOCAL_TZ).date().isoformat()
    for sid in page_stories(state, now)[0]:
        ru = headline_of(state, vectors, state["stories"][sid]["urls"])
        p = paged.setdefault(sid, {"days": []})
        p.update({"slug": arhiv_key(state, sid), "ru": ru, "sr": state.get("sr_heads", {}).get(ru) or p.get("sr", "")})
        if day not in p["days"]:
            p["days"].append(day)


def summarize(state: dict, vectors: dict, sid: str, ask) -> dict:
    """Итог темы от модели (SUMMARY_PROMPT): {"ru", "sr", "title_sr"}. Не вышло — {}: тема уйдёт в архив без итога."""
    urls = sorted(state["stories"][sid]["urls"], key=lambda u: _when(state, u))
    spread = urls[::max(len(urls) // (ARHIV_NEWS // 2), 1)][:ARHIV_NEWS // 2]
    picked = set(typical_of(vectors, urls, ARHIV_NEWS // 2)) | set(spread)
    content = json.dumps({"theme": state.get("names", {}).get(sid) or state["paged"].get(sid, {}).get("ru", ""),
                          "from": _when(state, urls[0])[:10], "to": _when(state, urls[-1])[:10], "count": len(urls),
                          "news": list(dict.fromkeys(stories.text_of(state["items"][u]) for u in urls if u in picked))},
                         ensure_ascii=False)
    try:
        answer, _ = ask(SUMMARY_PROMPT, content, SUMMARY_SCHEMA)
        return {k: " ".join(str(answer.get(k, "")).split()) for k in ("ru", "sr", "title_sr")}
    except Exception as exc:  # noqa: BLE001
        print(f"Сюжеты: итог {sid} для архива не получен — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return {}


# До 02.01 половина итогов кончалась фразой о самих новостях: «Других подробностей в новостях темы нет», «Новости темы на
# этом заканчиваются». Читателю она ничего не говорит — снимаем. Оговорки о достоверности (KEEP_RE) остаются: без них
# чужое утверждение выглядело бы фактом
ABOUT_NEWS_RE = re.compile(
    r"новост(и|ь|ях|ей|ям)\s+(темы|по (этой )?теме|о теме)|(в|по)\s+(этих |самих |последних |доступных )?новостях|"
    r"тем[аеы] (на этом )?(остановил|закончил|завершил|обрыва|заканчива|завершает)|на этом (тема|новости|сообщения)|"
    r"^(других|больше|дальнейш|иных|более)[^.]*\b(нет|не было|не сообщалось)\.?$|"
    r"\bvesti(ma)?\s+(o (ovoj )?temi|u temi|teme|iz teme)|\bu (ovim |tim |dostupnim |poslednjim )?vestima\b|"
    r"tem[aeiu] se (tu |ovde |na tome )?(zavr|zaustav)|na tome (se )?(tema|vesti)|"
    r"^(drugih|više|daljih|ostalih|novih)[^.]*\b(nema|nije bilo|nisu)\b", re.I)
KEEP_RE = re.compile(r"расследован|следстви|istrag|подтвер|опроверг|со слов|утвержд|обвин|приговор|также|potvr|demant|prema rečima|tvrd|optuž|presud|takođe", re.I)
SENTENCE_RE = re.compile(r"(?<=[.!?])\s+(?=[«„\"A-ZА-ЯЁČĆŠŽĐ0-9])")
CLAUSE_RE = re.compile(r"(;\s+|,\s+(?=(?:и|а|но|i|a|ali|dok)\s))")


def tidy_summary(text: str) -> str:
    """Итог без фраз о самих новостях; первая фраза — суть, её не трогаем."""
    about = lambda part: ABOUT_NEWS_RE.search(part) and not KEEP_RE.search(part)
    first, *rest = SENTENCE_RE.split(text.strip())
    out = [first]
    for sentence in rest:
        kept, *more = CLAUSE_RE.split(sentence)
        if about(kept):
            continue
        for sep, clause in zip(more[::2], more[1::2]):
            if about(clause):
                kept = kept.rstrip(" .") + "."
                break
            kept += sep + clause
        out.append(kept)
    return " ".join(out)


def tidy_record(record: dict, field: str = "summary") -> bool:
    """Чистит итоги записи темы (или строки поиска — field "s"); изменилось ли что-нибудь."""
    was = record.get(field) or {}
    record[field] = {lang: tidy_summary(text) for lang, text in was.items()}
    return record[field] != was


# Поиск по архиву (/ru/arhiv/): строка темы — адрес, названия, итог, даты, число новостей. Замороженные — в ветке,
# idx/<месяц последней новости>.json (дописываются при заморозке), живые темы из paged — site/arhiv/idx/live.json каждую
# сборку. Ищет браузер: ~600 байт на тему, около 10 МБ в год, грузит месяцы от новых к старым
def index_entry(record: dict) -> dict:
    return {"k": record["slug"], "ru": record["ru"], "sr": record.get("sr", ""), "s": record.get("summary", {}),
            "a": record["created"][:10], "b": record["updated"][:10], "n": len(record["news"])}


def index_add(record: dict) -> None:
    """Строка замороженной темы — в ARHIV_DIR/idx/<месяц>.json; тема с тем же адресом заменяется."""
    path = ARHIV_DIR / "idx" / f"{record['updated'][:7]}.json"
    try:
        rows = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        rows = []
    entry = index_entry(record)
    _arhiv_write(path, [r for r in rows if r["k"] != entry["k"]] + [entry])


def index_backfill() -> int:
    """Поиска ещё нет (ветка старше него) — строки всех замороженных тем из ARHIV_DIR/t/, один раз."""
    if (ARHIV_DIR / "idx").is_dir() or not (ARHIV_DIR / "t").is_dir():
        return 0
    done = 0
    for path in sorted((ARHIV_DIR / "t").glob("*.json")):
        try:
            record = json.loads(path.read_text("utf-8"))
        except ValueError:
            continue
        if "news" in record and record["news"]:
            index_add(record)
            done += 1
    (ARHIV_DIR / "idx").mkdir(exist_ok=True)
    return done


def archive_gone(state: dict, vectors: dict, ask, now: str, everything: bool = False) -> tuple[int, int]:
    """Перед forget_old: темы страницы, которые сейчас забудутся, — в архив (ARHIV_DIR/t/) с итогом; влитые в другую —
    перенаправлением. everything — все темы страницы (раскладка заново: у новых тем будут новые номера). Ветки архива
    нет (локальный запуск) — ничего не делает: темы помнятся, пока она не появится. Возвращает (заморожено, перенаправлено)."""
    if not ARHIV_DIR.is_dir():
        return 0, 0
    index_backfill()
    paged = state.setdefault("paged", {})
    # до архива страницы тем были только у топа: их адреса (slugs) — тоже в архив
    for sid, slug in state.get("slugs", {}).items():
        paged.setdefault(sid, {"slug": slug, "ru": state.get("names", {}).get(sid, ""), "sr": "", "days": []})
    cutoff = (datetime.fromisoformat(now) - FORGET).isoformat()
    owner = {it["part"]: it["story"] for it in state["items"].values() if it.get("story") and it.get("part")}
    frozen = moved = 0
    for sid in list(paged):
        key = arhiv_key(state, sid)
        if sid not in state["stories"]:  # влита в другую (её новости там) или убрана целиком
            keep = owner.get(sid)
            if keep and keep != sid and keep in state["stories"]:
                for k in {key, sid}:  # sid — для /unmerge по адресу (theme_of)
                    _arhiv_write(ARHIV_DIR / "t" / f"{k}.json", {"to": keep, "sid": sid})
                # тема, в которую влили, тоже должна уйти в архив, когда её забудут, — даже если в топе её не было
                paged.setdefault(keep, {"slug": arhiv_key(state, keep), "ru": state.get("names", {}).get(keep, ""),
                                        "sr": "", "days": []})
                moved += 1
            del paged[sid]
        elif everything or state["stories"][sid]["updated"] < cutoff:
            record = theme_record(state, sid)
            if summary := summarize(state, vectors, sid, ask):
                record["summary"] = {"ru": tidy_summary(summary["ru"]), "sr": tidy_summary(summary["sr"])}
                record["sr"] = record["sr"] or summary["title_sr"]
            record["frozen"] = now
            _arhiv_write(ARHIV_DIR / "t" / f"{key}.json", record)
            index_add(record)
            if key != sid:
                _arhiv_write(ARHIV_DIR / "t" / f"{sid}.json", {"see": key})
            del paged[sid]
            frozen += 1
    return frozen, moved


def day_top(state: dict, day: str) -> list[dict]:
    """Темы дня: все, что за день побывали в топе (state["top"][day] — у каждой своя страница и ссылка), по самой
    большой горячести за день. Тема, влитая с тех пор в другую, — той другой;
    у темы — новости и издания за этот день (по Белграду)."""
    owner = {it["part"]: it["story"] for it in state["items"].values() if it.get("story") and it.get("part")}
    heats = {}
    for sid, h in state.get("top", {}).get(day, {}).items():
        sid = sid if sid in state["stories"] else owner.get(sid, "")
        if sid in state["stories"]:
            heats[sid] = max(heats.get(sid, 0.0), h)
    out = []
    for sid in sorted(heats, key=heats.get, reverse=True):
        mine = [state["items"][u] for u in state["stories"][sid]["urls"]
                if datetime.fromisoformat(_when(state, u)).astimezone(LOCAL_TZ).date().isoformat() == day]
        p = state.get("paged", {}).get(sid, {})
        out.append({"sid": sid, "slug": arhiv_key(state, sid), "ru": state.get("names", {}).get(sid) or p.get("ru", ""),
                    "sr": p.get("sr", ""), "heat": heats[sid], "news": len(mine), "outlets": len({it["source"] for it in mine})})
    return out


def freeze_days(state: dict, today: str) -> int:
    """До note_top: топ прошедших дней (state["top"] помнит только сегодня) — в ARHIV_DIR/dni/<день>.json."""
    if not ARHIV_DIR.is_dir():
        return 0
    done = 0
    for day in sorted(state.get("top", {})):
        path = ARHIV_DIR / "dni" / f"{day}.json"
        if day < today and not path.exists():
            _arhiv_write(path, {"day": day, "themes": day_top(state, day)})
            done += 1
    return done


def write_arhiv(state: dict, shown: list[str]) -> list[dict]:
    """Данные архива для сайта: ветка (ARHIV_DIR) — в site/arhiv/, поверх — записи живых тем, бывших в топе: тема
    страницы — {"page": адрес} (404.html отправит на её страницу), остальные — целиком, с "live". Возвращает дни
    для страниц дней: [{"day", "themes"}], последний — сегодняшний, из state["top"]."""
    import shutil

    if ARHIV_DIR.is_dir():
        shutil.copytree(ARHIV_DIR, ARHIV_SITE, ignore=shutil.ignore_patterns(".git", "*.md"), dirs_exist_ok=True)
    on_page = set(shown)
    live = []
    for sid in state.get("paged", {}):
        if sid not in state["stories"]:
            continue
        key = arhiv_key(state, sid)
        record = theme_record(state, sid)
        _arhiv_write(ARHIV_SITE / "t" / f"{key}.json", {"page": key} if sid in on_page else {**record, "live": True})
        if key != sid:
            _arhiv_write(ARHIV_SITE / "t" / f"{sid}.json", {"see": key})
        live.append(index_entry(record))
    # поиск: живые темы — отдельным файлом, месяцы архива — списком, от новых к старым
    _arhiv_write(ARHIV_SITE / "idx" / "live.json", live)
    months = sorted((p.stem for p in (ARHIV_SITE / "idx").glob("????-??.json")), reverse=True)
    for month in months:  # итоги, написанные до tidy_summary
        rows = json.loads((ARHIV_SITE / "idx" / f"{month}.json").read_text("utf-8"))
        for row in rows:
            tidy_record(row, "s")
        _arhiv_write(ARHIV_SITE / "idx" / f"{month}.json", rows)
    _arhiv_write(ARHIV_SITE / "idx" / "months.json", months)
    days = []
    for path in sorted((ARHIV_DIR / "dni").glob("*.json")) if (ARHIV_DIR / "dni").is_dir() else []:
        try:
            days.append(json.loads(path.read_text("utf-8")))
        except ValueError:
            continue
    today = datetime.fromisoformat(state.get("built") or datetime.now(timezone.utc).isoformat()).astimezone(LOCAL_TZ).date().isoformat()
    if state.get("top", {}).get(today) and not any(d["day"] == today for d in days):
        days.append({"day": today, "themes": day_top(state, today), "going": True})
    return days


STEPS.update({SUMMARY_PROMPT: "итоги"})
