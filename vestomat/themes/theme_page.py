"""Одна тема на одном языке: карточка в списке тем (card) и её страница (page) — все новости по времени, по сторонам
(разделам), а у большой темы — и по эпизодам."""
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from vestomat import theme_card
from vestomat.themes.episodes import episodes
from vestomat.themes.reader import SITE_URL, Reader, dot, e, local
from vestomat.themes.state import count, headline_of, headline_url, script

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


# Большая тема: на странице — свежие новости каждого списка, все — в news.json (news_data), его догружает big-theme.js.
# 01.01 страница взрыва в Бариче (12 101 новость, каждая — в трёх видах) весила 25,7 МБ
BIG_FROM = 300
PORTION = 200  # по столько новостей видно сразу «по времени» и добавляет «Ещё»
EP_FIRST = 3   # в свёрнутом сюжете; то же число — в theme.js
SR_CAMP_FIRST = 8  # на странице сюжета — сколько новостей каждой стороны видно сразу


@dataclass
class Theme:
    """Тема и всё, что о ней посчитано. news — все новости, свежие сверху; per_camp — раздел → сколько его изданий
    писали; camps — то же по порядку сторон; eps — эпизоды (episodes.episodes), у небольшой темы пусто."""
    sid: str
    slug: str
    rank: int
    title: str
    ru_title: str
    created: str
    updated: str
    news: list[str]
    preview: list[str]
    outlets: int
    per_camp: Counter
    camps: list[tuple[str, int]]
    eps: list[tuple[dict, list[str]]]

    @property
    def big(self) -> bool:
        return len(self.news) >= BIG_FROM


def theme_of(r: Reader, vectors: dict, sid: str, rank: int) -> Theme:
    n, story = r.news, r.news.state["stories"][sid]
    urls = story["urls"]
    ru_title = headline_of(n.state, vectors, urls)
    title = (ru_title if r.lang == "ru" else
             n.state.get("sr_heads", {}).get(ru_title) or n.orig(headline_url(n.state, vectors, urls)))
    pairs = {(n.item(u)["section"], n.item(u)["source"]) for u in urls}
    per_camp = Counter(c for c, _ in pairs)
    news = n.newest(urls)
    return Theme(
        sid=sid, slug=n.slug(sid), rank=rank, title=title, ru_title=ru_title, created=story["created"], updated=story["updated"],
        news=news, preview=diverse_preview(news, lambda u: n.item(u)["section"], lambda u: n.item(u)["source"], n.when, n.core),
        outlets=len({source for _, source in pairs}), per_camp=per_camp,
        camps=sorted(per_camp.items(), key=lambda cn: n.place(cn[0])), eps=episodes(n.state, vectors, sid))


def _meta(r: Reader, t: Theme) -> str:
    return (f'{count(len(t.news), *r.L["news"])} · {count(t.outlets, *r.L["outlets"])} · '
            f'{r.L["since"]} {local(t.created, "%d.%m.")}')


def balance(r: Reader, per_camp: Counter) -> str:
    """«Писали». Стороны — только писали или нет, без чисел. Полоса долей всегда «побеждала» сторону, где больше изданий,
    а дроби (10/11) занижали: еженедельники (Radar) вне новостного цикла, колонки слияние иногда не берёт.
    Не писавшая основная сторона — приглушённо «nisu pisali». Остальные разделы — списком названий."""
    sides = [f'<span>{dot(c)}{r.camp(c)}</span>' if per_camp.get(c) else
             f'<span class="none">{dot(c)}{r.camp(c)}: {r.L["silent"]}</span>' for c in r.news.core]
    # стороны парами, пара не разрывается: строка переносится 2 + 2, а не одна сторона на новую строку
    pairs = "".join(f'<span class="pair">{"".join(sides[i:i + 2])}</span>' for i in range(0, len(sides), 2))
    others = [r.camp(c) for c in sorted(per_camp, key=r.news.place) if c not in r.news.core]
    rest = f'<span class="rest">{r.L["others"]} {" · ".join(others)}</span>' if others else ""
    return f'<p class="cov"><span class="what">{r.L["wrote"]}</span><span class="sides">{pairs}</span>{rest}</p>'


def card(r: Reader, t: Theme) -> str:
    """Тема в списке /{lang}/plot/: номер, заголовок, какие стороны писали, SR_FIRST новостей и ссылка на страницу."""
    label = f'{r.L["all"]} {count(len(t.news), *r.L["news"])}' if len(t.news) > SR_FIRST else r.L["page"]
    return (f'<article class="story" id="{t.sid}"><div class="lhs"><h2><span class="rank">{t.rank}</span><a href="{t.slug}/" '
            f'target="_blank">{e(t.title)}</a></h2><div class="indent"><p class="meta">{_meta(r, t)}</p>{balance(r, t.per_camp)}</div></div>'
            f'<div class="rhs indent">{r.rows(t.preview)}<a class="all" href="{t.slug}/" target="_blank">{label} →</a></div></article>')


def _fresh(r: Reader, key: str, html: str, left: int) -> str:
    """Список большой темы: свежие новости и «Ещё»; left — сколько не показано. Подпись кнопки ставит big-theme.js."""
    return f'<div data-list="{e(key)}">{html}</div><button class="ep-more" type="button" data-n="{max(left, 0)}"></button>'


def news_data(r: Reader, t: Theme) -> dict:
    """news.json большой темы — все новости, свежие сверху: [адрес, заголовок, издание, день, время, раздел, номер сюжета,
    данные плашки]. Издание, день и раздел — номера в своих списках; в плашке — только то, чего нет в самой строке."""
    episode = {u: k for k, (_, members) in enumerate(t.eps) for u in members}
    sources, days, sections = {}, {}, {}
    news = []
    for u in t.news:
        it, when, title = r.news.item(u), r.news.when(u), r.title(u)
        usual = {"title": title, "lang": "sr", "src": it["source"]}
        plate = {k: v for k, v in r.plate(u).items() if usual.get(k) != v}
        news.append([u, title, sources.setdefault(it["source"], len(sources)), days.setdefault(r.day_name(when), len(days)), when,
                     sections.setdefault(it["section"], len(sections)), episode.get(u, -1), plate or 0])
    return {"sources": list(sources), "days": list(days), "sections": list(sections), "news": news}


def _big_script(r: Reader) -> tuple[str, str]:
    """Строка «загружаю / не загрузилось» и скрипт — он до остальных: они смотрят, есть ли window.big."""
    texts = {k: r.L[k] for k in ("news", "more", "less", "of", "loading", "failed", "retry")}
    config = {"src": "news.json?v=" + "".join(c for c in r.news.now if c.isdigit()), "portion": PORTION,
              "first": {"time": PORTION, "c": SR_CAMP_FIRST, "e": EP_FIRST}, **texts}
    return ('<p class="big-note" id="big-note" role="status" hidden></p>',
            script("big-theme.js").replace("/*BIG*/", json.dumps(config, ensure_ascii=False)))


def _by_camps(r: Reader, t: Theme) -> str:
    """По сторонам: SR_CAMP_FIRST свежих новостей каждой, остальные раскрываются на месте. Не писавшая основная сторона —
    на своём месте приглушённым заголовком «не писали», как кнопка в фильтре."""
    def block(c: str) -> str:
        if not t.per_camp.get(c):
            return f'<section class="col"><h3 class="group none">{dot(c)}{r.camp(c)}: {r.L["silent"]}</h3></section>'
        mine = [u for u in t.news if r.news.item(u)["section"] == c]
        rest = mine[SR_CAMP_FIRST:]
        news = _fresh(r, f"c:{c}", r.rows(mine[:SR_CAMP_FIRST]), len(rest)) if t.big else None
        more = (f'<details class="more"><summary>{r.L["more"]} {count(len(rest), *r.L["news"])}</summary>{r.rows(rest)}</details>'
                if rest else "")
        return (f'<section class="col"><h3 class="group">{dot(c)}{r.camp(c)} <span class="n">'
                f'{count(t.per_camp[c], *r.L["outlets"])} · {count(len(mine), *r.L["news"])}</span></h3>'
                f'{news or r.rows(mine[:SR_CAMP_FIRST]) + more}</section>')

    return "".join(block(c) for c in _shown_camps(r, t))


def _shown_camps(r: Reader, t: Theme) -> list[str]:
    """Разделы страницы по порядку: кто писал и основные стороны, даже если молчали."""
    silent = [c for c in r.news.core if not t.per_camp.get(c)]
    return sorted([c for c, _ in t.camps] + silent, key=r.news.place)


def _chips(r: Reader, t: Theme) -> str:
    """Фильтр по разделам заменяет на странице «Писали»: не писавшая основная сторона — приглушённой некликабельной
    кнопкой «не писали». Один раздел — фильтровать нечего, тогда остаётся «Писали»."""
    if len(t.camps) < 2:
        return ""
    chips = "".join(
        f'<button class="chip" data-s="{e(c)}" aria-pressed="false">{dot(c)}{r.camp(c)}</button>' if t.per_camp.get(c) else
        f'<span class="chip none">{dot(c)}{r.camp(c)}: {r.L["silent"]}</span>' for c in _shown_camps(r, t))
    return (f'<nav class="chips" data-view="{"eps time" if t.eps else "time"}">'
            f'<button class="chip" aria-pressed="true">{r.L["all"]}</button>{chips}</nav>')


def _by_episodes(r: Reader, t: Theme) -> str:
    """Большая тема — по эпизодам: список свёрнутых эпизодов, внутри — по дням."""
    day = lambda u: local(r.news.when(u), "%Y-%m-%d")
    theme_days = sorted({day(u) for u in t.news})

    def spark(members: list[str]) -> str:  # полоска по дням темы: высота — сколько новостей эпизода в этот день
        per_day = Counter(day(u) for u in members)
        top = max(per_day.values())
        title = ", ".join(f"{d[8:]}.{d[5:7]}.: {per_day[d]}" for d in theme_days)
        bars = "".join(f'<i{"" if per_day[d] else " class=z"} style="height:{max(2, round(16 * per_day[d] / top))}px"></i>'
                       for d in theme_days)
        return f'<span class="spark" title="{title}">{bars}</span>'

    def episode(k: int, ep: dict, members: list[str]) -> str:
        newest = r.news.newest(members)
        news = (_fresh(r, f"e:{k}", r.rows(newest[:EP_FIRST]), len(newest) - EP_FIRST) if t.big else
                r.by_days(newest) + '<button class="ep-more" type="button"></button>')
        first, last = (local(r.news.when(members[k]), "%d.%m.") for k in (0, -1))
        span = first if first == last else f"{first}–{last}"
        return (f'<section class="ep" data-open="0"><h3 class="ep-t">{e(ep[r.lang])}</h3>'
                f'<div class="ep-line">{spark(members)}<span>{span} · <span class="k">'
                f'{count(len(members), *r.L["news"])}</span></span></div>{news}</section>')

    return "".join(episode(k, ep, members) for k, (ep, members) in enumerate(t.eps))


def url_of(r: Reader, t: Theme) -> str:
    return f"{SITE_URL}/{r.lang}/plot/{t.slug}/"


# Страницу темы открываем поисковикам, если о ней писало столько изданий. Она остаётся по тому же адресу и после ухода
# темы из топа (past_pages.py), поэтому порог не даёт копиться мелочи: 02.01 под него попали 20 из 30 тем топа и 397 из
# 629 архивных
OPEN_FROM = 10
# темы, которые закрыли от поиска по просьбе (написали на kontakt@vestomat.rs): номера «s123», без имён — репозиторий
# публичный
CLOSED: set[str] = set()


def is_open(sid: str, slug: str, outlets: int) -> bool:
    return outlets >= OPEN_FROM and slug != sid and sid not in CLOSED


def about(r: Reader, per_camp: Counter, outlets: int, news: int) -> str:
    """Описание страницы для поисковой выдачи, пока у темы нет итога: сколько изданий и какие стороны писали."""
    sides = ", ".join(r.camp_names.get(c, c) for c in sorted(per_camp, key=r.news.place))
    return f'{r.L["kicker"]}: {count(outlets, *r.L["outlets"])}, {count(news, *r.L["news"])}. {r.L["wrote"]} {sides}.'


def search_tags(r: Reader, slug: str, text: str) -> str:
    """Теги открытой страницы: описание, постоянный адрес и та же страница на другом языке."""
    here = f"{SITE_URL}/{r.lang}/plot/{slug}/"
    links = "".join(f'<link rel="alternate" hreflang="{lang}" href="{SITE_URL}/{lang}/plot/{slug}/">' for lang in ("sr", "ru"))
    return f'<meta name="description" content="{e(text)}"><link rel="canonical" href="{here}">{links}'


def og_tags(r: Reader, t: Theme) -> str:
    """Превью ссылки (Telegram, WhatsApp). Рисует и картинку card.png; адрес её — с версией: мессенджеры кэшируют превью."""
    stats = f'{count(t.outlets, *r.L["outlets"])} · {count(len(t.news), *r.L["news"])}'
    sides = [(c, r.camp_names.get(c, c), bool(t.per_camp.get(c))) for c in r.news.core]
    version = hashlib.md5(json.dumps([t.title, stats, sides], ensure_ascii=False).encode()).hexdigest()[:8]
    drawn = theme_card.render(
        r.L["dir"] / t.slug / "card.png", title=t.title, kicker=r.L["kicker"], stats=stats, label=r.L["wrote"],
        sides=sides, silent=r.L["silent"], footer=r.L["card_foot"], url=f"vestomat.rs/{r.lang}")
    image = (f'<meta property="og:image" content="{url_of(r, t)}card.png?v={version}">'
             f'<meta property="og:image:width" content="1200"><meta property="og:image:height" content="630">'
             f'<meta name="twitter:card" content="summary_large_image">') if drawn else ""
    return (f'<meta property="og:type" content="article"><meta property="og:site_name" content="Vestomat">'
            f'<meta property="og:title" content="{e(t.title)}"><meta property="og:url" content="{url_of(r, t)}">'
            f'<meta property="og:description" content="{e(stats)}">{image}')


def page(r: Reader, t: Theme, og: str, before: str, after: str) -> str:
    """Страница темы; before и after — адреса соседних тем (пусто — соседа нет)."""
    L, chips = r.L, _chips(r, t)
    share = (f'<button class="share" type="button" data-url="{url_of(r, t)}" data-title="{e(t.title)}" data-lang="{r.lang}">'
             f'{L["share"]}</button>')
    by_ep = f'<button data-show="eps" aria-pressed="true">{L["by_ep"]}</button>' if t.eps else ""
    eps = (f'<div data-view="eps" class="narrow" data-forms="{"|".join(L["news"])}" data-more="{L["more"]}" data-less="{L["less"]}">'
           f'{_by_episodes(r, t)}</div>') if t.eps else ""
    by_time = _fresh(r, "time", r.by_days(t.news[:PORTION]), len(t.news) - PORTION) if t.big else r.by_days(t.news)
    note, big_script = _big_script(r) if t.big else ("", "")
    back = f'<a href="../{before}/">← {L["prev"]}</a>' if before else "<span></span>"
    forth = f'<a href="../{after}/">{L["next"]} →</a>' if after else "<span></span>"
    opened = is_open(t.sid, t.slug, t.outlets)
    tags = search_tags(r, t.slug, about(r, t.per_camp, t.outlets, len(t.news))) if opened else ""
    return f"""{r.head(f"{t.title} — Vestomat", f"{t.slug}/", tags + og, index=opened)}
<a class="back" href="{L["home"]}#teme">← {L["title"]}</a>
<h1>{e(t.title)}</h1>
<p class="meta">{t.rank}. {L["nth"]} · {_meta(r, t)} · {L["last"]} {local(t.updated, "%d.%m.")} {L["at"]} {local(t.updated, "%H:%M")} {share}</p>
{"" if chips else balance(r, t.per_camp)}
<div class="seg" role="group">{by_ep}<button data-show="time" aria-pressed="{"false" if t.eps else "true"}">{L["by_time"]}</button><button data-show="camps" aria-pressed="false">{L["by_side"]}</button></div>
{chips}{note}
{eps}
<div data-view="time" class="narrow"{" hidden" if t.eps else ""}>{by_time}</div>
<div data-view="camps" class="cols" hidden>{_by_camps(r, t)}</div>
<nav class="nav">{back}{forth}</nav>
</div>{big_script}{r.script}{r.share_script}</body></html>"""
