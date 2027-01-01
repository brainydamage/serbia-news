"""Страницы тем для читателей: /sr/plot/, /ru/plot/ и themes.json — вид «Темы» на главной."""
import hashlib
import html
import json
import re
import sys
import traceback
from collections import Counter
from datetime import datetime, timedelta, timezone

from vestomat import stories, theme_card
from vestomat.themes.state import (
    LOCAL_TZ, NEWS, OUTLETS, PAGE_WINDOW, ROOT, SOURCES_FILE, SR_SPECTRUM, asset, count, headline_of, headline_url,
    page_stories, script,
)
from vestomat.themes.episodes import episodes
from vestomat.themes.archive import write_arhiv
from vestomat.themes.archive_pages import ARHIV_STYLE, arhiv_pages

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


SR_PAGE_DIR = ROOT / "site" / "sr" / "plot"
SR_NEWS, SR_OUTLETS = ("vest", "vesti", "vesti"), ("medij", "medija", "medija")
SR_FIRST = 5  # сколько свежих новостей сюжета видно на главной; все — на странице сюжета
# 03.12: пять самых свежих часто были перепечатками одного лагеря (Informer, Pink, Srbija Danas за 15 минут), так что
# на главной — по одной свежей от каждой стороны, а не просто пять последних. Окно сперва было 36 часов, и 05.12 в
# «Сбор подписей за Зорану Михайлович» государственные и близкие к SNS (писали 3-го) выпали, а места заняли четыре синие
# перепечатки одного заявления. Новость двухдневной давности с датой рядом — тоже сведения: кто о новом повороте молчит.
# Окно — неделя, чтобы в долгой теме не всплывало совсем старое; в доборе — не больше SR_FIRST_PER_CAMP от стороны
SR_FIRST_WINDOW = timedelta(days=7)
SR_FIRST_PER_CAMP = 2


def diverse_preview(news: list, section_of, source_of, when_of, core: list, n: int = SR_FIRST) -> list:
    """n новостей для карточки темы из news (свежие сверху): сначала самая свежая от каждой основной стороны (core),
    потом от остальных разделов (региональные, иностранные…) — внутри — кто писал позже, первыми; затем свежие от ещё
    не показанных изданий (не больше SR_FIRST_PER_CAMP от стороны); затем что осталось.
    Берутся только новости не старше SR_FIRST_WINDOW от самой свежей; если их меньше n — просто самые свежие.
    Порядок показа — по времени, свежие сверху."""
    if len(news) <= n:
        return list(news)
    top = datetime.fromisoformat(when_of(news[0]))
    recent = [u for u in news if top - datetime.fromisoformat(when_of(u)) <= SR_FIRST_WINDOW]
    if len(recent) <= n:
        return news[:n]
    picked, camps, outlets = [], set(), set()
    for main in (True, False):  # по одной от стороны: первой встречается самая свежая
        for u in recent:
            if (section_of(u) in core) == main and section_of(u) not in camps and len(picked) < n:
                picked.append(u)
                camps.add(section_of(u))
                outlets.add(source_of(u))
    per_camp = Counter(section_of(u) for u in picked)

    def add(u: str) -> None:
        picked.append(u)
        outlets.add(source_of(u))
        per_camp[section_of(u)] += 1

    for u in recent:  # добор — издания, которых ещё нет, не больше SR_FIRST_PER_CAMP от стороны
        if len(picked) < n and u not in picked and source_of(u) not in outlets and per_camp[section_of(u)] < SR_FIRST_PER_CAMP:
            add(u)
    for u in recent:  # затем повторы изданий, с тем же пределом; и только если не хватило — что угодно
        if len(picked) < n and u not in picked and per_camp[section_of(u)] < SR_FIRST_PER_CAMP:
            add(u)
    for u in recent:
        if len(picked) < n and u not in picked:
            add(u)
    order = {u: i for i, u in enumerate(news)}
    return sorted(picked, key=order.get)


SR_CAMP_FIRST = 8  # на странице сюжета — сколько новостей каждой стороны видно сразу
SR_COLORS = {"independent": "#1d4ed8", "investigations": "#8ec7c3", "progov": "#dc2626", "state": "#c084fc",
             "mainstream": "#71827a", "economy": "#9e8f55", "foreign-sr": "#e6b690", "foreign": "#ef7f16",
             "reddit": "#8a423a", "trends": "#3087b3", "regional": "#38d64e"}  # как --c-* в template.html
SR_STYLE = asset("theme.css").replace("COLORS", "".join(f"--c-{c}:{v};" for c, v in SR_COLORS.items()))
TEMPLATE_FILE = ROOT / "vestomat" / "template.html"
ARTICLES_FILE = ROOT / "cache" / "articles.json"  # essences.py: у каких новостей worker знает текст статьи ("tx")


def share_parts() -> tuple[str, str]:
    """«Поделиться» — тот же код и стили, что на главной (метки /*share*/ и /*share-css*/ в template.html)."""
    text = TEMPLATE_FILE.read_text("utf-8")
    js = re.findall(r"/\*share\*/(.*?)/\*/share\*/", text, re.S)
    css = re.findall(r"/\*share-css\*/(.*?)/\*/share-css\*/", text, re.S)
    if len(js) != 1 or len(css) != 1:
        raise ValueError(f"template.html: меток «Поделиться» {len(js)} js и {len(css)} css, ждали по одной")
    return css[0], js[0]


def winter_parts() -> tuple[str, str, str]:
    """Праздничный скин (бадняк, искры, снежинки в шапке) — те же стили и скрипты, что на главной: куски template.html
    между метками /*winter-css*/, /*winter-head*/ (классы по дате — до шапки) и /*winter*/ (искры и снежинки — после).
    Меток нет — без скина."""
    text = TEMPLATE_FILE.read_text("utf-8")
    parts = [re.findall(rf"/\*{m}\*/(.*?)/\*/{m}\*/", text, re.S) for m in ("winter-css", "winter-head", "winter")]
    if any(len(p) != 1 for p in parts):
        return "", "", ""
    css, head, body = (p[0] for p in parts)
    return css, f"<script>{head}</script>", f"<script>{body}</script>"


def plate_parts() -> tuple[str, str]:
    """Плашка новости — тот же код и те же стили, что на главной: куски template.html между метками /*plate*/ и
    /*plate-css*/. Так страница темы не расходится с главной, когда плашку меняют."""
    text = TEMPLATE_FILE.read_text("utf-8")
    js = re.findall(r"/\*plate\*/(.*?)/\*/plate\*/", text, re.S)
    css = re.findall(r"/\*plate-css\*/(.*?)/\*/plate-css\*/", text, re.S)
    if len(js) != 3 or len(css) != 1:
        raise ValueError(f"template.html: меток плашки {len(js)} js и {len(css)} css, ждали 3 и 1")
    return css[0], "".join(js)


# Плашка на страницах тем: строки уже в HTML, скрипт навешивает на них ту же плашку, что на главной (wirePlate).
# Данные новостей (оригинал, подводка, перевод, tx) — в PLATE, только для новостей этой страницы. Вокруг кода из шаблона —
# то, что на главной берётся из остального скрипта: состояние, статистика, высота липкой шапки
PLATE_SCRIPT = script("plate.js") + """
<script data-goatcounter="https://vestomat.goatcounter.com/count" async src="https://gc.zgo.at/count.v5.js"
        integrity="sha384-atnOLvQb9t+jTSipvd75X2yginT4PjVbqDdlJAmxMm+wYElFmeR6EmLP5bYeoRVQ" crossorigin="anonymous"></script>"""
SR_HEAD = """<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">{robots}
<meta name="theme-color" content="#ffffff" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#282c35" media="(prefers-color-scheme: dark)">
<title>{title}</title>
<link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="icon" href="/icon.svg" type="image/svg+xml">
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Nunito:wght@400;700;900&display=swap">
<style>{style}</style></head><body>{site}<div class="wrap">"""
# время новости — как на главной: «5 min», «3 h», старше суток — дата. Переключатель на странице сюжета — по времени
# (по дням) или по сторонам (разделам)
SR_SCRIPT = script("theme.js")
# шапка как на главной: курс, погода и воздух — из /version.json (их пишет build.py), алфавит и поиск — на месте.
# Переводы букв, иконки погоды и уровни воздуха — как в template.html
HEADER_SCRIPT = script("header.js")

# тексты страниц тем на двух языках: /sr/plot/ — сербский (заголовки новостей оригинальные), /ru/plot/ — русский
# (заголовок сюжета — тот же, что на /plot/, новости — в переводе, как на /ru/)
READER = {
    "sr": {
        "dir": SR_PAGE_DIR, "html_lang": "sr-Latn", "home": "/", "news": SR_NEWS, "outlets": SR_OUTLETS,
        "title": "Teme dana", "lead": "O čemu piše najviše medija", "site": "Srbija: vesti",
        "views": ("Mediji", "Sve vesti", "Teme"), "lang_names": ("Srpski", "Русский"), "search": "Pretraga", "to_top": "Na vrh",
        "info": {"din": "din", "city": "Beograd", "air": "vazduh", "rateHint": "Srednji kurs NBS za",
                 "airHint": "Evropski indeks kvaliteta vazduha", "updated": "ažurirano", "outlets": SR_OUTLETS,
                 "aqi": ["dobar", "prihvatljiv", "umeren", "loš", "veoma loš", "izuzetno loš"]}, "updated": "ažurirano", "at": "u",
        "since": "od", "all": "Sve", "page": "Stranica teme", "wrote": "Pisali su:", "silent": "nisu pisali", "kicker": "Kako o tome pišu u Srbiji",
        "card_foot": "Jedna vest očima različitih medija", "share": "Podeli",
        "others": "Ostali mediji:", "nth": "tema dana", "last": "poslednja", "by_time": "Po vremenu",
        "by_side": "Po stranama", "by_ep": "Po događajima", "more": "Još", "less": "Skupi", "prev": "Prethodna tema", "next": "Sledeća tema",
        "none": "Još nema tema.", "min": "min", "h": "h",
        "arhiv": "Arhiva tema", "arhiv_lead": "Teme dana — sve teme koje su tog dana bile među glavnim",
        "day_lead": "sve teme koje su tog dana bile među glavnim", "day_going": "dan još traje, lista se dopunjava",
        "that_day": "tog dana", "prev_day": "Prethodni dan", "next_day": "Sledeći dan", "to_arhiv": "Arhiva po danima",
        "in_days": "Među temama dana:", "live": "Tema se još prati, ali trenutno nije među glavnim.",
        "find": "Pronađi temu: dizel, Čupić, REM…", "found_none": "Ništa nije pronađeno", "live_now": "o temi se još piše",
        "notfound": "Ove teme nema u arhivi", "notfound_lead": "Možda je adresa netačna. Teme po danima su u arhivi.",
        "months_nom": ["Januar", "Februar", "Mart", "April", "Maj", "Jun", "Jul", "Avgust", "Septembar", "Oktobar",
                       "Novembar", "Decembar"],
        "days": ["ponedeljak", "utorak", "sreda", "četvrtak", "petak", "subota", "nedelja"],
        "months": ["januara", "februara", "marta", "aprila", "maja", "juna", "jula", "avgusta", "septembra",
                   "oktobra", "novembra", "decembra"],
    },
    "ru": {
        "dir": ROOT / "site" / "ru" / "plot", "html_lang": "ru", "home": "/ru/", "news": NEWS, "outlets": OUTLETS,
        "title": "Темы дня", "lead": "О чём пишет больше всего изданий", "site": "Сербия: новости",
        "views": ("Издания", "Лента", "Темы"), "lang_names": ("Srpski", "Русский"), "search": "Поиск", "to_top": "Наверх",
        "info": {"din": "дин", "city": "Белград", "air": "воздух", "rateHint": "Средний курс Народного банка Сербии на",
                 "airHint": "Европейский индекс качества воздуха", "updated": "обновлено", "outlets": OUTLETS,
                 "aqi": ["хороший", "приемлемый", "умеренный", "плохой", "очень плохой", "крайне плохой"]}, "updated": "обновлено", "at": "в",
        "since": "с", "all": "Все", "page": "Страница темы", "wrote": "Писали:", "silent": "не писали", "kicker": "Как об этом пишут в Сербии",
        "card_foot": "Одна новость глазами разных изданий", "share": "Поделиться",
        "others": "Остальные издания:", "nth": "тема дня", "last": "последняя", "by_time": "По времени",
        "by_side": "По сторонам", "by_ep": "По сюжетам", "more": "Ещё", "less": "Свернуть", "prev": "Предыдущая тема", "next": "Следующая тема",
        "none": "Тем пока нет.", "min": "мин", "h": "ч",
        "arhiv": "Архив тем", "arhiv_lead": "Темы дня — все темы, которые за день побывали среди главных",
        "day_lead": "все темы, которые за день побывали среди главных", "day_going": "день ещё идёт, список пополняется",
        "that_day": "за день", "prev_day": "Предыдущий день", "next_day": "Следующий день", "to_arhiv": "Архив по дням",
        "in_days": "В темах дня:", "live": "Тему ещё пишут, но сейчас её нет среди главных.",
        "find": "Найти тему: дизель, Чупич, REM…", "found_none": "Ничего не нашлось", "live_now": "тему ещё пишут",
        "notfound": "Такой темы в архиве нет", "notfound_lead": "Возможно, адрес неточный. Темы по дням — в архиве.",
        "months_nom": ["Январь", "Февраль", "Март", "Апрель", "Май", "Июнь", "Июль", "Август", "Сентябрь", "Октябрь",
                       "Ноябрь", "Декабрь"],
        "days": ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"],
        "months": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября",
                   "ноября", "декабря"],
    },
}
SITE_URL = "https://vestomat.rs"
THEMES_FILE = ROOT / "site" / "themes.json"


def write_sr_page(state: dict, vectors: dict, archive: dict) -> None:
    """Темы для читателя: /sr/plot/ и /ru/plot/ (те же сюжеты, порядок и новости, что на /plot/, без служебного) и
    site/themes.json — для вида «Teme / Темы» на главной. Ошибка здесь не роняет сюжеты."""
    try:
        _write_reader(state, vectors, archive)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        print("Сюжеты: страницы тем не обновились", file=sys.stderr)


def _write_reader(state: dict, vectors: dict, archive: dict) -> None:
    """Оформление — как у главной (template.html): Nunito, те же цвета и строки новостей «время · издание заголовок».
    Главная /sr/plot/: сюжет — номер, заголовок, какие стороны писали, SR_FIRST свежих новостей и ссылка на страницу
    сюжета sX/: там все новости — по времени (по дням) или по сторонам (разделам). Состав и порядок — как на /plot/."""
    e = html.escape
    config = json.loads(SOURCES_FILE.read_text("utf-8"))
    now = state.get("built") or datetime.now(timezone.utc).isoformat(timespec="seconds")
    # порядок сторон — SR_SPECTRUM, один на все сюжеты и все дни; за ними остальные разделы, как в sources.json
    core = [s["id"] for s in config["sections"] if s["id"] in SR_SPECTRUM]
    core.sort(key=SR_SPECTRUM.index)
    camp_order = core + [s["id"] for s in config["sections"] if s["id"] not in core]
    shown, _, _ = page_stories(state, now)
    shifts = rank_shifts(state, shown, now)
    slugs = state.get("slugs", {})
    slug_of = lambda sid: slugs.get(sid) or sid  # noqa: E731 — адрес темы: слово по смыслу, пока нет — номер
    redirects = {}  # sid → (куда, og-теги) для страниц-перенаправлений со старых адресов sNNN
    sr_heads = state.get("sr_heads", {})

    def local(iso: str, fmt: str) -> str:
        return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime(fmt)

    def orig(u: str) -> str:  # старше архива и без orig — остаётся только перевод
        it = state["items"][u]
        return it.get("orig") or archive.get(u, {}).get("title") or it["title"]

    def when(u: str) -> str:
        return state["items"][u].get("published", state["items"][u]["seen"])

    def dot(section: str) -> str:
        return f'<span class="dot" style="background:var(--c-{e(section)})"></span>'

    stories_data = []
    plate_css, plate_js = plate_parts()
    share_css, share_js = share_parts()
    winter_css, winter_head, winter_script = winter_parts()
    share_script = ("<script>" + share_js + "document.querySelectorAll('.share').forEach(b => b.addEventListener('click', () => "
                    "shareLink(b.dataset.url, b.dataset.title, 'share-theme', b.dataset.lang, b)));</script>")
    try:
        texts = json.loads(ARTICLES_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        texts = {}
    try:
        days = write_arhiv(state, shown)
    except Exception:  # noqa: BLE001 — без архива страницы тем всё равно нужны
        traceback.print_exc()
        days = None
    for lang, L in READER.items():
        camp_names = {s["id"]: s["title"] if lang == "sr" else s.get("title_ru", s["title"]) for s in config["sections"]}

        def news_title(u: str) -> str:
            return orig(u) if lang == "sr" else state["items"][u]["title"]

        # разметка строки — как у главной (li.item > .row): нажатие раскрывает под ней ту же плашку (PLATE_SCRIPT)
        def row(u: str) -> str:
            it = state["items"][u]
            return (f'<li class="item" data-s="{e(it["section"])}"><div class="row"><time class="time" datetime="{e(when(u))}">'
                    f'{local(when(u), "%H:%M")}</time><a class="head" href="{e(u)}" target="_blank" rel="noopener" draggable="false">'
                    f'<span class="src">{dot(it["section"])}{e(it["source"])}</span>{e(news_title(u))}</a></div></li>')

        def plate(page: str) -> str:
            """Скрипт плашки с данными новостей этой страницы: оригинал заголовка и подводки — из архива, перевод (на
            русской), tx — можно ли просить описание от ИИ. Новости старше архива — без подводки: в плашке только кнопки"""
            items = {}
            for u in dict.fromkeys(html.unescape(m) for m in re.findall(r'<a class="head" href="([^"]+)"', page)):
                it, a = state["items"].get(u, {}), archive.get(u, {})
                ru = a.get("ru") or None
                d = {"title": a.get("title") or orig(u), "lang": a.get("lang") or "sr", "src": it.get("source") or a.get("source", "")}
                if a.get("summary"):
                    d["summary"] = a["summary"]
                if tx := texts.get(u, {}).get("tx"):
                    d["tx"] = tx
                if lang == "ru" and ru:
                    d["ru"] = ru
                elif tx and ru:  # по-сербски перевод не показывается, но описание просят только у переведённых
                    d["ru"] = {"title": ru.get("title", "")}
                items[u] = d
            data = json.dumps({"lang": lang, "items": items}, ensure_ascii=False).replace("</", "<\\/")
            return PLATE_SCRIPT.replace("/*CODE*/", plate_js).replace("/*PLATE*/", data)

        def day_name(iso: str) -> str:  # без «danas / juče»: страница статична, а читают её и назавтра
            d = datetime.fromisoformat(iso).astimezone(LOCAL_TZ).date()
            return f"{L['days'][d.weekday()].capitalize()}, {d.day} {L['months'][d.month - 1]}" if lang == "ru" else \
                f"{L['days'][d.weekday()].capitalize()}, {d.day}. {L['months'][d.month - 1]}"

        def head(title: str, here: str, og: str = "", base: str = "plot", index: bool | None = None) -> str:
            """Шапка — как на главной: иконка и название сайта, язык, вид («Темы» выбран). here — путь этой страницы
            внутри /{lang}/{base}/, переключатель языка ведёт на ту же страницу другого языка. index — пускать ли
            поисковики (по умолчанию — только на хаб, here пустой)"""
            home = L["home"]
            views = "".join(f'<a href="{home}#{hash_}"{" aria-current=\"page\"" if hash_ == "teme" else ""}>{e(name)}</a>'
                            for hash_, name in zip(("mediji", "lenta", "teme"), L["views"]))
            langs = "".join(f'<a href="/{code}/{base}/{here}"{" aria-current=\"page\"" if code == lang else ""}>'
                            f'<span class="full">{e(name)}</span><span class="short">{code.upper()}</span></a>'
                            for code, name in zip(("sr", "ru"), L["lang_names"]))
            # алфавит — только по-сербски, как на главной; по-русски он невидим, но держит место — кнопки там же
            hide = ' style="visibility:hidden" aria-hidden="true"' if lang == "ru" else ""
            scripts = (f'<div class="seg" id="script" title="Srpski tekst: kao u originalu, latinicom ili ćirilicom"{hide}>'
                       '<button data-v="orig">Original</button><button data-v="lat">Lat</button>'
                       '<button data-v="cyr">Ћир</button></div>')
            site = (f'{winter_head}<div class="topline" id="info"></div><header class="site"><div class="bar"><div class="brand">'
                    f'<a class="name" href="{home}"><img class="logo" src="/icon.svg" width="28" height="28" alt="Vestomat">'
                    f'{e(L["site"])}</a><span class="updated" id="updated"><b>Vestomat</b> · {L["updated"]} '
                    f'{local(now, "%H:%M")}</span></div><div class="controls">{scripts}<div class="seg" id="lang">{langs}</div>'
                    f'<div class="controls-row"><div class="seg" id="view">{views}</div><span class="search-box">'
                    f'<input class="search" id="q" type="search" autocomplete="off" placeholder="{L["search"]}">'
                    f'<button class="search-clear" id="q-clear" type="button" hidden>×</button></span></div></div></div></header>'
                    f'<button class="to-top" id="to-top" type="button" hidden title="{L["to_top"]}" aria-label="{L["to_top"]}">↑</button>')
            # в поиске — только хабы /sr/plot/ и /ru/plot/: адрес вечный, а страница темы пропадает (404), когда тема уходит
            robots = ("" if (not here if index is None else index) else '<meta name="robots" content="noindex,nofollow">') + og
            return SR_HEAD.format(title=e(title), style=plate_css + share_css + SR_STYLE + ARHIV_STYLE + winter_css, lang=L["html_lang"], site=site, robots=robots)

        script = (SR_SCRIPT.replace("MIN", L["min"]).replace("HOURS", L["h"])
                  + HEADER_SCRIPT.replace("/*CFG*/", json.dumps({"lang": lang, **L["info"]}, ensure_ascii=False))
                  + winter_script)
        cards, pages = [], {}
        for k, sid in enumerate(shown, 1):
            story = state["stories"][sid]
            urls = story["urls"]
            items = [state["items"][u] for u in urls]
            ru_head = headline_of(state, vectors, urls)
            title = ru_head if lang == "ru" else sr_heads.get(ru_head) or orig(headline_url(state, vectors, urls))
            # стороны — только писали или нет, без чисел. Полоса долей всегда «побеждала» сторону, где больше изданий,
            # а дроби (10/11) занижали: еженедельники (Radar) вне новостного цикла, колонки слияние иногда не берёт.
            # Не писавшая основная сторона — приглушённо «nisu pisali». Остальные разделы — списком названий
            per_camp = Counter(c for c, _ in {(it["section"], it["source"]) for it in items})
            camps = sorted(per_camp.items(), key=lambda cn: camp_order.index(cn[0]) if cn[0] in camp_order else 99)

            def side(c: str) -> str:
                name = e(camp_names.get(c, c))
                return (f'<span>{dot(c)}{name}</span>' if per_camp.get(c) else
                        f'<span class="none">{dot(c)}{name}: {L["silent"]}</span>')

            others = [e(camp_names.get(c, c)) for c, _ in camps if c not in core]
            # стороны парами, пара не разрывается: строка переносится 2 + 2, а не одна сторона на новую строку
            sides = [side(c) for c in core]
            pairs = "".join(f'<span class="pair">{"".join(sides[i:i + 2])}</span>' for i in range(0, len(sides), 2))
            balance = (f'<p class="cov"><span class="what">{L["wrote"]}</span><span class="sides">{pairs}</span>'
                       + (f'<span class="rest">{L["others"]} {" · ".join(others)}</span>' if others else "") + '</p>')
            news = sorted(urls, key=lambda u: (when(u), state["items"][u]["n"]), reverse=True)
            eps = episodes(state, vectors, sid)
            outlets = len({it["source"] for it in items})
            meta = (f'{count(len(urls), *L["news"])} · {count(outlets, *L["outlets"])} · '
                    f'{L["since"]} {local(story["created"], "%d.%m.")}')
            more = (f'<a class="all" href="{slug_of(sid)}/" target="_blank">{L["all"]} {count(len(urls), *L["news"])} →</a>'
                    if len(news) > SR_FIRST else f'<a class="all" href="{slug_of(sid)}/" target="_blank">{L["page"]} →</a>')
            preview = diverse_preview(news, lambda u: state["items"][u]["section"], lambda u: state["items"][u]["source"], when,
                                      core)
            cards.append(
                f'<article class="story" id="{sid}"><div class="lhs"><h2><span class="rank">{k}</span><a href="{slug_of(sid)}/" '
                f'target="_blank">{e(title)}</a></h2><div class="indent"><p class="meta">{meta}</p>{balance}</div></div>'
                f'<div class="rhs indent"><ul class="items">{"".join(row(u) for u in preview)}</ul>{more}</div></article>')
            if lang == "sr":  # для главной: обоих языков сразу, новости — те же, что в карточке
                stories_data.append({
                    "id": sid, "slug": slug_of(sid), "news": len(urls), "outlets": outlets, "created": story["created"], "shift": shifts[sid],
                    "title": {"sr": title, "ru": ru_head}, "wrote": [c for c in core if per_camp.get(c)],
                    "others": [c for c, _ in camps if c not in core],
                    "items": [{"url": u, "source": state["items"][u]["source"], "section": state["items"][u]["section"],
                               "date": when(u), "sr": orig(u), "ru": state["items"][u]["title"]} for u in preview]})

            # страница сюжета: по времени (по дням) — первой вкладкой; по сторонам — в порядке camp_order, свежие сверху
            def camp_block(c: str, n: int) -> str:  # SR_CAMP_FIRST свежих, остальные стороны — раскрываются на месте
                mine = [u for u in news if state["items"][u]["section"] == c]
                rest = mine[SR_CAMP_FIRST:]
                more = (f'<details class="more"><summary>{L["more"]} {count(len(rest), *L["news"])}</summary>'
                        f'<ul class="items">{"".join(row(u) for u in rest)}</ul></details>' if rest else "")
                return (f'<section class="col"><h3 class="group">{dot(c)}{e(camp_names.get(c, c))} <span class="n">'
                        f'{count(n, *L["outlets"])} · {count(len(mine), *L["news"])}</span></h3>'
                        f'<ul class="items">{"".join(row(u) for u in mine[:SR_CAMP_FIRST])}</ul>{more}</section>')

            # не писавшая основная сторона — на своём месте приглушённым заголовком «не писали», как кнопка в фильтре
            def silent_block(c: str) -> str:
                return (f'<section class="col"><h3 class="group none">{dot(c)}{e(camp_names.get(c, c))}: '
                        f'{L["silent"]}</h3></section>')

            blocks = [(c, camp_block(c, n)) for c, n in camps] + [(c, silent_block(c)) for c in core if not per_camp.get(c)]
            blocks.sort(key=lambda cb: camp_order.index(cb[0]) if cb[0] in camp_order else 99)
            by_camp = "".join(b for _, b in blocks)
            # фильтр по разделам заменяет на странице «Писали»: разделы, что писали, в порядке сторон, а не писавшая
            # основная сторона — приглушённой некликабельной кнопкой «не писали». Один раздел — фильтровать нечего,
            # тогда остаётся «Писали»
            def chip(c: str) -> str:
                name = e(camp_names.get(c, c))
                if per_camp.get(c):
                    return f'<button class="chip" data-s="{e(c)}" aria-pressed="false">{dot(c)}{name}</button>'
                return f'<span class="chip none">{dot(c)}{name}: {L["silent"]}</span>'
            order = [c for c in camp_order if per_camp.get(c) or c in core] + [c for c, _ in camps if c not in camp_order]
            chips = ("" if len(camps) < 2 else
                     f'<nav class="chips" data-view="{"eps time" if eps else "time"}"><button class="chip" aria-pressed="true">{L["all"]}</button>'
                     + "".join(chip(c) for c in order) + '</nav>')
            def by_days(urls_: list[str]) -> str:  # новости по дням, свежие сверху
                out, current = [], None
                for u in urls_:
                    d = day_name(when(u))
                    if d != current:
                        out.append(("</ul>" if current else "") + f'<h3 class="group">{e(d)}</h3><ul class="items">')
                        current = d
                    out.append(row(u))
                return "".join(out) + "</ul>"

            by_day = [by_days(news)]
            # большая тема — по эпизодам: список свёрнутых эпизодов, внутри — по дням. Этот вид — первым

            theme_days = sorted({local(when(u), "%Y-%m-%d") for u in urls})

            def spark(members: list[str]) -> str:  # полоска по дням темы: высота — сколько новостей сюжета в этот день
                per_day = Counter(local(when(u), "%Y-%m-%d") for u in members)
                top = max(per_day.values())
                title = ", ".join(f"{d[8:]}.{d[5:7]}.: {per_day[d]}" for d in theme_days)
                return (f'<span class="spark" title="{title}">' + "".join(
                    f'<i{"" if per_day[d] else " class=z"} style="height:{max(2, round(16 * per_day[d] / top))}px"></i>'
                    for d in theme_days) + '</span>')

            def episode(ep: dict, members: list[str]) -> str:
                first, last = local(when(members[0]), "%d.%m."), local(when(members[-1]), "%d.%m.")
                span = first if first == last else f"{first}–{last}"
                return (f'<section class="ep" data-open="0"><h3 class="ep-t">{e(ep[lang])}</h3>'
                        f'<div class="ep-line">{spark(members)}<span>{span} · <span class="k">'
                        f'{count(len(members), *L["news"])}</span></span></div>'
                        f'{by_days(sorted(members, key=lambda u: (when(u), state["items"][u]["n"]), reverse=True))}'
                        f'<button class="ep-more" type="button"></button></section>')
            by_ep = "".join(episode(ep, m) for ep, m in eps)
            # карточка для превью ссылки (Telegram, WhatsApp): og:image с версией — мессенджеры кэшируют превью
            sides_card = [(c, camp_names.get(c, c), bool(per_camp.get(c))) for c in core]
            card_stats = f'{count(outlets, *L["outlets"])} · {count(len(urls), *L["news"])}'
            card_ver = hashlib.md5(json.dumps([title, card_stats, sides_card], ensure_ascii=False).encode()).hexdigest()[:8]
            page_url = f"{SITE_URL}/{lang}/plot/{slug_of(sid)}/"
            has_card = theme_card.render(
                L["dir"] / slug_of(sid) / "card.png", title=title, kicker=L["kicker"], stats=card_stats, label=L["wrote"],
                sides=sides_card, silent=L["silent"], footer=L["card_foot"], url=f"vestomat.rs/{lang}")
            og = (f'<meta property="og:type" content="article"><meta property="og:site_name" content="Vestomat">'
                  f'<meta property="og:title" content="{e(title)}"><meta property="og:url" content="{page_url}">'
                  f'<meta property="og:description" content="{e(card_stats)}">'
                  + (f'<meta property="og:image" content="{page_url}card.png?v={card_ver}">'
                     f'<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
                     f'<meta name="twitter:card" content="summary_large_image">' if has_card else ""))
            share = (f'<button class="share" type="button" data-url="{page_url}" data-title="{e(title)}" data-lang="{lang}">'
                     f'{L["share"]}</button>')
            prev = f'<a href="../{slug_of(shown[k - 2])}/">← {L["prev"]}</a>' if k > 1 else "<span></span>"
            after = f'<a href="../{slug_of(shown[k])}/">{L["next"]} →</a>' if k < len(shown) else "<span></span>"
            redirects[sid] = (page_url, title, og)
            pages[sid] = f"""{head(f"{title} — Vestomat", f"{slug_of(sid)}/", og)}
<a class="back" href="{L["home"]}#teme">← {L["title"]}</a>
<h1>{e(title)}</h1>
<p class="meta">{k}. {L["nth"]} · {meta} · {L["last"]} {local(story["updated"], "%d.%m.")} {L["at"]} {local(story["updated"], "%H:%M")} {share}</p>
{"" if chips else balance}
<div class="seg" role="group">{f'<button data-show="eps" aria-pressed="true">{L["by_ep"]}</button>' if eps else ""}<button data-show="time" aria-pressed="{"false" if eps else "true"}">{L["by_time"]}</button><button data-show="camps" aria-pressed="false">{L["by_side"]}</button></div>
{chips}
{f'<div data-view="eps" class="narrow" data-forms="{"|".join(L["news"])}" data-more="{L["more"]}" data-less="{L["less"]}">{by_ep}</div>' if eps else ""}
<div data-view="time" class="narrow"{" hidden" if eps else ""}>{"".join(by_day)}</div>
<div data-view="camps" class="cols" hidden>{by_camp}</div>
<nav class="nav">{prev}{after}</nav>
</div>{script}{share_script}</body></html>"""

        page = f"""{head(f"{L['title']} — Vestomat", "")}
<h1>{L["title"]}</h1>
<p class="lead">{L["lead"]} · {L["updated"]} {local(now, "%d.%m.")} {L["at"]} {local(now, "%H:%M")}</p>
{"".join(cards) or f"<p>{L['none']}</p>"}
<p class="to-arhiv"><a href="/{lang}/arhiv/">{L["to_arhiv"]} →</a></p>
</div>{script}</body></html>"""
        L["dir"].mkdir(parents=True, exist_ok=True)
        with_plate = lambda text: text.replace("</body>", plate(text) + "</body>")  # noqa: E731
        (L["dir"] / "index.html").write_text(with_plate(page), "utf-8")
        for sid, text in pages.items():
            (L["dir"] / slug_of(sid)).mkdir(exist_ok=True)
            (L["dir"] / slug_of(sid) / "index.html").write_text(with_plate(text), "utf-8")
            if slug_of(sid) != sid:  # старый адрес sNNN ведёт на новый; og — чтобы превью ссылки не пропало
                target, title, og = redirects[sid]
                (L["dir"] / sid).mkdir(exist_ok=True)
                (L["dir"] / sid / "index.html").write_text(
                    f'<!doctype html><html lang="{L["html_lang"]}"><head><meta charset="utf-8">'
                    f'<meta name="robots" content="noindex,nofollow"><title>{e(title)} — Vestomat</title>{og}'
                    f'<link rel="canonical" href="{target}"><meta http-equiv="refresh" content="0;url={target}"></head>'
                    f'<body><a href="{target}">{e(title)}</a>'
                    f'<script>location.replace({json.dumps(target)} + location.search + location.hash)</script></body></html>', "utf-8")
        if days is not None:
            try:
                arhiv_pages(state, lang, L, head, script, shown, days)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                print("Сюжеты: страницы архива не обновились", file=sys.stderr)
    THEMES_FILE.write_text(json.dumps({"built": now, "stories": stories_data}, ensure_ascii=False), "utf-8")
