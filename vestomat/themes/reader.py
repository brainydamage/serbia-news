"""Общее для страниц тем и архива: шапка сайта, строка новости, плашка, скрипты. Оформление — как у главной
(template.html): Nunito, те же цвета и строки новостей «время · издание заголовок»."""
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime
from functools import cached_property

from vestomat.themes.reader_texts import READER
from vestomat.themes.state import LOCAL_TZ, ROOT, SOURCES_FILE, SR_SPECTRUM, asset, script

SITE_URL = "https://vestomat.rs"
SR_COLORS = {"independent": "#1d4ed8", "investigations": "#8ec7c3", "progov": "#dc2626", "state": "#c084fc",
             "mainstream": "#71827a", "economy": "#9e8f55", "foreign-sr": "#e6b690", "foreign": "#ef7f16",
             "reddit": "#8a423a", "trends": "#3087b3", "regional": "#38d64e"}  # как --c-* в template.html
SR_STYLE = asset("theme.css").replace("COLORS", "".join(f"--c-{c}:{v};" for c, v in SR_COLORS.items()))
TEMPLATE_FILE = ROOT / "vestomat" / "template.html"
ARTICLES_FILE = ROOT / "cache" / "articles.json"  # essences.py: у каких новостей worker знает текст статьи ("tx")
ARHIV_STYLE = asset("archive.css")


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
COUNTER = """
<script data-goatcounter="https://vestomat.goatcounter.com/count" async src="https://gc.zgo.at/count.v5.js"
        integrity="sha384-atnOLvQb9t+jTSipvd75X2yginT4PjVbqDdlJAmxMm+wYElFmeR6EmLP5bYeoRVQ" crossorigin="anonymous"></script>"""
PLATE_SCRIPT = script("plate.js") + COUNTER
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

e = html.escape


def local(iso: str, fmt: str) -> str:
    return datetime.fromisoformat(iso).astimezone(LOCAL_TZ).strftime(fmt)


def dot(section: str) -> str:
    return f'<span class="dot" style="background:var(--c-{e(section)})"></span>'


@dataclass
class News:
    """Новости и разделы — одни на оба языка. now — время сборки; archive — новости ленты (build.py)."""
    state: dict
    archive: dict
    now: str

    def __post_init__(self) -> None:
        self.sections = json.loads(SOURCES_FILE.read_text("utf-8"))["sections"]
        # порядок сторон — SR_SPECTRUM, один на все сюжеты и все дни; за ними остальные разделы, как в sources.json
        self.core = sorted((s["id"] for s in self.sections if s["id"] in SR_SPECTRUM), key=SR_SPECTRUM.index)
        self.camp_order = self.core + [s["id"] for s in self.sections if s["id"] not in self.core]

    def item(self, u: str) -> dict:
        return self.state["items"][u]

    def orig(self, u: str) -> str:  # старше архива и без orig — остаётся только перевод
        it = self.item(u)
        return it.get("orig") or self.archive.get(u, {}).get("title") or it["title"]

    def when(self, u: str) -> str:
        return self.item(u).get("published", self.item(u)["seen"])

    def newest(self, urls: list[str]) -> list[str]:
        """Свежие сверху."""
        return sorted(urls, key=lambda u: (self.when(u), self.item(u)["n"]), reverse=True)

    def place(self, camp: str) -> int:
        """Место раздела на странице; раздела уже нет в sources.json — в конце."""
        return self.camp_order.index(camp) if camp in self.camp_order else 99

    def slug(self, sid: str) -> str:
        """Адрес темы: слово по смыслу, пока нет — номер."""
        return self.state.get("slugs", {}).get(sid) or sid

    @cached_property
    def texts(self) -> dict:
        try:
            return json.loads(ARTICLES_FILE.read_text("utf-8"))
        except (OSError, ValueError):
            return {}


class Reader:
    """Страницы на одном языке: lang — «sr» или «ru», L — тексты (READER)."""

    def __init__(self, news: News, lang: str) -> None:
        self.news, self.lang, self.L = news, lang, READER[lang]
        self.camp_names = {s["id"]: s["title"] if lang == "sr" else s.get("title_ru", s["title"]) for s in news.sections}
        plate_css, self.plate_js = plate_parts()
        share_css, share_js = share_parts()
        winter_css, self.winter_head, winter_script = winter_parts()
        self.style = plate_css + share_css + SR_STYLE + ARHIV_STYLE + winter_css
        self.script = (SR_SCRIPT.replace("MIN", self.L["min"]).replace("HOURS", self.L["h"])
                       + HEADER_SCRIPT.replace("/*CFG*/", json.dumps({"lang": lang, **self.L["info"]}, ensure_ascii=False))
                       + winter_script)
        self.share_script = (
            "<script>" + share_js + "document.querySelectorAll('.share').forEach(b => b.addEventListener('click', () => "
            "shareLink(b.dataset.url, b.dataset.title, 'share-theme', b.dataset.lang, b)));</script>")

    def camp(self, c: str) -> str:
        """Название раздела для HTML."""
        return e(self.camp_names.get(c, c))

    def title(self, u: str) -> str:
        """Заголовок новости: по-сербски — как у издания, по-русски — перевод."""
        return self.news.orig(u) if self.lang == "sr" else self.news.item(u)["title"]

    def row(self, u: str) -> str:
        """Строка новости. Разметка — как у главной (li.item > .row): нажатие раскрывает под ней ту же плашку (plate)."""
        it = self.news.item(u)
        return self.line(u, it["section"], it["source"], self.title(u), self.news.when(u))

    @staticmethod
    def line(u: str, section: str, source: str, title: str, when: str) -> str:
        return (f'<li class="item" data-s="{e(section)}"><div class="row"><time class="time" datetime="{e(when)}">'
                f'{local(when, "%H:%M")}</time><a class="head" href="{e(u)}" target="_blank" rel="noopener" draggable="false">'
                f'<span class="src">{dot(section)}{e(source)}</span>{e(title)}</a></div></li>')

    def rows(self, urls: list[str]) -> str:
        return f'<ul class="items">{"".join(self.row(u) for u in urls)}</ul>'

    def day_name(self, iso: str) -> str:  # без «danas / juče»: страница статична, а читают её и назавтра
        d = datetime.fromisoformat(iso).astimezone(LOCAL_TZ).date()
        day, month = self.L["days"][d.weekday()].capitalize(), self.L["months"][d.month - 1]
        return f"{day}, {d.day} {month}" if self.lang == "ru" else f"{day}, {d.day}. {month}"

    def by_days(self, urls: list[str]) -> str:
        """Новости по дням; urls — свежие сверху."""
        days = {}
        for u in urls:
            days.setdefault(self.day_name(self.news.when(u)), []).append(u)
        return "".join(f'<h3 class="group">{e(day)}</h3>{self.rows(mine)}' for day, mine in days.items())

    def head(self, title: str, here: str, og: str = "", base: str = "plot", index: bool | None = None) -> str:
        """Начало страницы до её содержания. Шапка — как на главной: иконка и название сайта, язык, вид («Темы» выбран).
        here — путь этой страницы внутри /{lang}/{base}/, переключатель языка ведёт на ту же страницу другого языка.
        index — пускать ли поисковики; по умолчанию — только на хабы /sr/plot/ и /ru/plot/ (here пустой): страницы
        мелких тем пропадают (404), когда тема уходит, а крупных — остаются (theme_page.is_open)."""
        robots = "" if (not here if index is None else index) else '<meta name="robots" content="noindex,nofollow">'
        return SR_HEAD.format(title=e(title), style=self.style, lang=self.L["html_lang"], site=self._site(here, base),
                              robots=robots + og)

    def _site(self, here: str, base: str) -> str:
        L, home, current = self.L, self.L["home"], ' aria-current="page"'
        views = "".join(f'<a href="{home}#{hash_}"{current if hash_ == "teme" else ""}>{e(name)}</a>'
                        for hash_, name in zip(("mediji", "lenta", "teme"), L["views"]))
        langs = "".join(f'<a href="/{code}/{base}/{here}"{current if code == self.lang else ""}>'
                        f'<span class="full">{e(name)}</span><span class="short">{code.upper()}</span></a>'
                        for code, name in zip(("sr", "ru"), L["lang_names"]))
        # алфавит — только по-сербски, как на главной; по-русски он невидим, но держит место — кнопки там же
        hide = ' style="visibility:hidden" aria-hidden="true"' if self.lang == "ru" else ""
        scripts = (f'<div class="seg" id="script" title="Srpski tekst: kao u originalu, latinicom ili ćirilicom"{hide}>'
                   '<button data-v="orig">Original</button><button data-v="lat">Lat</button>'
                   '<button data-v="cyr">Ћир</button></div>')
        return (f'{self.winter_head}<div class="topline" id="info"></div><header class="site"><div class="bar"><div class="brand">'
                f'<a class="name" href="{home}"><img class="logo" src="/icon.svg" width="28" height="28" alt="Vestomat">'
                f'{e(L["site"])}</a><span class="updated" id="updated"><b>Vestomat</b> · {L["updated"]} '
                f'{local(self.news.now, "%H:%M")}</span></div><div class="controls">{scripts}<div class="seg" id="lang">{langs}</div>'
                f'<div class="controls-row"><div class="seg" id="view">{views}</div><span class="search-box">'
                f'<input class="search" id="q" type="search" autocomplete="off" placeholder="{L["search"]}">'
                f'<button class="search-clear" id="q-clear" type="button" hidden>×</button></span></div></div></div></header>'
                f'<button class="to-top" id="to-top" type="button" hidden title="{L["to_top"]}" aria-label="{L["to_top"]}">↑</button>')

    def with_plate(self, page: str) -> str:
        """Страница со скриптом плашки и данными её новостей: оригинал заголовка и подводки — из архива, перевод (на
        русской), tx — можно ли просить описание от ИИ. Новости старше архива — без подводки: в плашке только кнопки."""
        urls = dict.fromkeys(html.unescape(m) for m in re.findall(r'<a class="head" href="([^"]+)"', page))
        data = json.dumps({"lang": self.lang, "items": {u: self.plate(u) for u in urls}}, ensure_ascii=False)
        plate = PLATE_SCRIPT.replace("/*CODE*/", self.plate_js).replace("/*PLATE*/", data.replace("</", "<\\/"))
        return page.replace("</body>", plate + "</body>")

    def plate(self, u: str) -> dict:
        it, a = self.news.item(u), self.news.archive.get(u, {})
        ru = a.get("ru") or None
        out = {"title": a.get("title") or self.news.orig(u), "lang": a.get("lang") or "sr",
               "src": it.get("source") or a.get("source", "")}
        if a.get("summary"):
            out["summary"] = a["summary"]
        if tx := self.news.texts.get(u, {}).get("tx"):
            out["tx"] = tx
        if self.lang == "ru" and ru:
            out["ru"] = ru
        elif tx and ru:  # по-сербски перевод не показывается, но описание просят только у переведённых
            out["ru"] = {"title": ru.get("title", "")}
        return out
