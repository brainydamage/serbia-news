"""Страницы тем для читателей: /sr/plot/, /ru/plot/ и themes.json — вид «Темы» на главной. Шапка и строки новостей —
reader.py, карточка и страница одной темы — theme_page.py, страницы ушедших тем — past_pages.py,
архив — archive_pages.py."""
import json
import sys
import traceback
from datetime import datetime, timedelta, timezone

from vestomat import stories
from vestomat.themes import past_pages, theme_page
from vestomat.themes.archive import write_arhiv
from vestomat.themes.archive_pages import arhiv_pages
from vestomat.themes.reader import News, Reader, local
from vestomat.themes.state import PAGE_WINDOW, ROOT, page_stories
from vestomat.themes.theme_page import Theme

THEMES_FILE = ROOT / "site" / "themes.json"
SHIFT_HOURS = 6  # «место за 6 ч» в списке тем на главной


def rank_shifts(state: dict, shown: list[str], now: str) -> dict[str, int | None]:
    """На сколько мест тема поднялась (+) или опустилась (−) за SHIFT_HOURS; None — тема тогда ещё не писалась или была
    за пределами топа (SHOW_TOP): места считаются только по топу, иначе выходит «▲99» с 130-го места.
    Историю не храним: горячесть пересчитывается на тот момент по новостям, вышедшим до него (как stories.heat), и
    сравниваются места среди видимых сюжетов. Состав сюжета берётся нынешний — после склеек цифра приблизительная."""
    then = datetime.fromisoformat(now) - timedelta(hours=SHIFT_HOURS)
    heats = {}
    for sid, story in state["stories"].items():
        if not stories.visible(state, sid):
            continue
        latest = {}
        for u in story["urls"]:
            it = state["items"][u]
            t = datetime.fromisoformat(it.get("published", it["seen"]))
            if t <= then:
                latest[it["source"]] = max(latest.get(it["source"], t), t)
        if not latest or max(latest.values()) < then - PAGE_WINDOW:
            continue
        weight = stories.FOREIGN_HEAT if state.get("serbia", {}).get(sid) == "foreign" else 1
        weight *= stories.ROUTINE_HEAT if state.get("routine", {}).get(sid) else 1
        heats[sid] = weight * sum(0.5 ** ((then - t) / stories.HEAT_HALF_LIFE) for t in latest.values())
    before = {sid: i for i, sid in enumerate(sorted(heats, key=lambda sid: heats[sid], reverse=True)[:stories.SHOW_TOP])}
    return {sid: (before[sid] - k if sid in before else None) for k, sid in enumerate(shown)}


def write_sr_page(state: dict, vectors: dict, archive: dict) -> None:
    """Темы для читателя: /sr/plot/ и /ru/plot/ и site/themes.json — для вида «Teme / Темы» на главной. Ошибка здесь не
    роняет сюжеты."""
    try:
        _write_reader(state, vectors, archive)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("Сюжеты: страницы тем не обновились", file=sys.stderr)


def _write_reader(state: dict, vectors: dict, archive: dict) -> None:
    now = state.get("built") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    shown, _, _ = page_stories(state, now)
    news = News(state, archive, now)
    try:
        days = write_arhiv(state, shown)
    except Exception:  # noqa: BLE001 — без архива страницы тем всё равно нужны
        traceback.print_exc()
        days = None
    readers, top = [], []
    for lang in ("sr", "ru"):
        reader = Reader(news, lang)
        themes = [theme_page.theme_of(reader, vectors, sid, k) for k, sid in enumerate(shown, 1)]
        _write_themes(reader, themes)
        if lang == "sr":  # оба заголовка есть уже здесь: русский — ru_title
            shifts = rank_shifts(state, shown, now)
            data = {"built": now, "stories": [_for_main(news, t, shifts[t.sid]) for t in themes]}
            top = themes
        readers.append(reader)
    if days is not None:
        past = set()
        try:
            past = past_pages.write_past(readers, top)
        except Exception:  # noqa: BLE001 — архив без них целый: ссылки ведут на его страницу темы
            traceback.print_exc()
            print("Сюжеты: страницы ушедших тем не обновились", file=sys.stderr)
        try:
            for reader in readers:
                arhiv_pages(reader, shown, days, past)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            print("Сюжеты: страницы архива не обновились", file=sys.stderr)
    THEMES_FILE.write_text(json.dumps(data, ensure_ascii=False), "utf-8")


def _write_themes(r: Reader, themes: list[Theme]) -> None:
    """Список тем и страница каждой."""
    root = r.L["dir"]
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(r.with_plate(_hub(r, themes)), "utf-8")
    slugs = ["", *(t.slug for t in themes), ""]
    for k, t in enumerate(themes, 1):
        og = theme_page.og_tags(r, t)
        (root / t.slug).mkdir(exist_ok=True)
        (root / t.slug / "index.html").write_text(r.with_plate(theme_page.page(r, t, og, slugs[k - 1], slugs[k + 1])), "utf-8")
        if t.big:
            data = json.dumps(theme_page.news_data(r, t), ensure_ascii=False, separators=(",", ":"))
            (root / t.slug / "news.json").write_text(data, "utf-8")
        if t.slug != t.sid:
            (root / t.sid).mkdir(exist_ok=True)
            (root / t.sid / "index.html").write_text(_redirect(r, t, og), "utf-8")


def _hub(r: Reader, themes: list[Theme]) -> str:
    L, now = r.L, r.news.now
    cards = "".join(theme_page.card(r, t) for t in themes)
    return f"""{r.head(f"{L['title']} — Vestomat", "")}
<h1>{L["title"]}</h1>
<p class="lead">{L["lead"]} · {L["updated"]} {local(now, "%d.%m.")} {L["at"]} {local(now, "%H:%M")}</p>
{cards or f"<p>{L['none']}</p>"}
<p class="to-arhiv"><a href="/{r.lang}/arhiv/">{L["to_arhiv"]} →</a></p>
</div>{r.script}</body></html>"""


def _redirect(r: Reader, t: Theme, og: str) -> str:
    """Старый адрес темы (sNNN) ведёт на новый; og — чтобы превью ссылки не пропало."""
    return past_pages.redirect(r, theme_page.url_of(r, t), t.title, '<meta name="robots" content="noindex,nofollow">', og)


def _for_main(news: News, t: Theme, shift: int | None) -> dict:
    """Тема для главной (themes.json): оба языка сразу, новости — те же, что в карточке."""
    return {
        "id": t.sid, "slug": t.slug, "news": len(t.news), "outlets": t.outlets, "created": t.created, "shift": shift,
        "title": {"sr": t.title, "ru": t.ru_title}, "wrote": [c for c in news.core if t.per_camp.get(c)],
        "others": [c for c, _ in t.camps if c not in news.core],
        "items": [{"url": u, "source": news.item(u)["source"], "section": news.item(u)["section"], "date": news.when(u),
                   "sr": news.orig(u), "ru": news.item(u)["title"]} for u in t.preview]}
