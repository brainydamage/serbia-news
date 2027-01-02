"""Постоянные адреса тем (с 02.01.2027). Тема ушла из топа — по её адресу /{lang}/plot/<адрес>/ остаётся лёгкая страница:
итог, кто писал, PAST_NEWS новостей и ссылка на архив со всеми. Так поисковик видит страницу, а не 404. Только для тем,
открытых поисковикам (theme_page.is_open); у мелких всё по-прежнему: 404.html ведёт с их адреса в архив.
Тема, влитая в другую, — перенаправление на ту, если у той страница есть.

Данные — записи /arhiv/t/*.json, которые уже написал archive.write_arhiv. Их тысячи, поэтому читаем по одной, а стили и
скрипты — общими файлами: в каждой странице они занимали бы 60 КБ из 75."""
import hashlib
import json
import re
from collections import Counter
from datetime import datetime

from vestomat.themes import theme_page
from vestomat.themes.archive import ARHIV_SITE, tidy_record
from vestomat.themes.reader import COUNTER, SITE_URL, Reader, e, local
from vestomat.themes.state import ROOT, count

PAST_NEWS = 20  # новостей на странице: от разных сторон и изданий, как в карточке темы
SITEMAP = ROOT / "site" / "sitemap-themes.xml"
NUMBER = re.compile(r"s\d+")  # адрес-номер: у темы ещё нет слова, такие не открываем


def write_past(readers: list[Reader], shown: list[theme_page.Theme]) -> set[str]:
    """Страницы ушедших тем, перенаправления со влитых и карта сайта. Возвращает адреса ушедших тем, у которых есть
    страница."""
    shared = {r.lang: _shared_files(r) for r in readers}
    updated = {t.slug: t.updated for t in shown if theme_page.is_open(t.sid, t.slug, t.outlets)}
    on_page, past, moved = {t.slug for t in shown}, set(), {}
    for path in sorted((ARHIV_SITE / "t").glob("*.json")):
        try:
            text = path.read_text("utf-8")
            record = json.loads(text)
        except ValueError:
            continue
        key = path.stem
        if to := record.get("to") or record.get("see"):
            moved[key] = to
        elif record.get("news"):
            if tidy_record(record):
                path.write_text(json.dumps(record, ensure_ascii=False, separators=(",", ":")), "utf-8")
            if key not in on_page and theme_page.is_open(record["sid"], key, len({n[1] for n in record["news"]})):
                for r in readers:
                    _write(r, key, _page(r, record, shared[r.lang]))
                past.add(key)
                updated[key] = record["updated"]
    for key in moved:
        target = _follow(moved, key)
        if not NUMBER.fullmatch(key) and key not in on_page and (target in on_page or target in past):
            for r in readers:
                _write(r, key, redirect(r, f"{SITE_URL}/{r.lang}/plot/{target}/", r.L["title"]))
    _sitemap(updated)
    return past


def redirect(r: Reader, target: str, title: str, robots: str = "", og: str = "") -> str:
    """Страница, которая сразу ведёт на target."""
    return (f'<!doctype html><html lang="{r.L["html_lang"]}"><head><meta charset="utf-8">'
            f'{robots}<title>{e(title)} — Vestomat</title>{og}'
            f'<link rel="canonical" href="{target}"><meta http-equiv="refresh" content="0;url={target}"></head>'
            f'<body><a href="{target}">{e(title)}</a>'
            f'<script>location.replace({json.dumps(target)} + location.search + location.hash)</script></body></html>')


def _follow(moved: dict, key: str) -> str:
    """Куда в конце концов ведёт адрес: тему могли вливать не раз."""
    for _ in range(8):  # столько же шагов у 404.html
        if key not in moved:
            break
        key = moved[key]
    return key


def _write(r: Reader, slug: str, page: str) -> None:
    out = r.L["dir"] / slug
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(page, "utf-8")


def _shared_files(r: Reader) -> dict[str, str]:
    """Стили и скрипты страниц темы — файлами рядом с архивом: {что стоит в обычной странице: тег на файл}. Версия в
    адресе — чтобы после правки браузер не взял старые из кэша."""
    root = ROOT / "site" / r.lang / "arhiv"
    root.mkdir(parents=True, exist_ok=True)
    code = lambda html: "\n".join(re.findall(r"<script>(.*?)</script>", html, re.S))

    def put(name: str, text: str) -> str:
        (root / name).write_text(text, "utf-8")
        return f"/{r.lang}/arhiv/{name}?v={hashlib.md5(text.encode()).hexdigest()[:8]}"

    tags = {f"<style>{r.style}</style>": f'<link rel="stylesheet" href="{put("page.css", r.style)}">',
            r.script: f'<script src="{put("page.js", code(r.script))}"></script>'}
    if r.winter_head:  # классы праздничного скина — до шапки, поэтому отдельно от остального
        tags[r.winter_head] = f'<script src="{put("winter.js", code(r.winter_head))}"></script>'
    return tags


def _page(r: Reader, record: dict, shared: dict[str, str]) -> str:
    L, slug = r.L, record["slug"]
    title = (record["sr"] or record["ru"]) if r.lang == "sr" else record["ru"]
    news = record["news"][::-1]  # свежие сверху
    per_camp = Counter(c for c, _ in {(n[2], n[1]) for n in news})
    outlets = len({n[1] for n in news})
    summary = (record.get("summary") or {}).get(r.lang, "")
    picked = theme_page.diverse_preview(list(range(len(news))), lambda i: news[i][2], lambda i: news[i][1], lambda i: news[i][0],
                                        r.news.core, PAST_NEWS)
    days = {}
    for when, source, section, ru, orig, url in (news[i] for i in picked):
        days.setdefault(r.day_name(when), []).append(r.line(url, section, source, (orig or ru) if r.lang == "sr" else ru, when))
    rows = "".join(f'<h3 class="group">{e(day)}</h3><ul class="items">{"".join(lines)}</ul>' for day, lines in days.items())
    first, last = (local(n[0], "%d.%m.%Y") for n in (news[-1], news[0]))
    meta = f'{count(len(news), *L["news"])} · {count(outlets, *L["outlets"])} · {first if first == last else f"{first}–{last}"}'
    about = (f'<p class="sum">{e(summary)}</p><p class="meta">{L["by_ai"]} <a href="mailto:kontakt@vestomat.rs">kontakt@vestomat.rs</a></p>'
             if summary else f'<p class="lead">{L["live"]}</p>' if record.get("live") else "")
    in_days = ", ".join(f'<a href="/{r.lang}/arhiv/{d}/">{datetime.fromisoformat(d):%d.%m}.</a>' for d in record.get("days", []))
    archive = f'/{r.lang}/arhiv/tema/#{slug}'
    everything = (f'<p class="to-arhiv"><a href="{archive}">{L["all"]} {count(len(news), *L["news"])} →</a></p>'
                  if len(news) > len(picked) else "")
    text = summary or theme_page.about(r, per_camp, outlets, len(news))
    og = (f'<meta property="og:type" content="article"><meta property="og:site_name" content="Vestomat">'
          f'<meta property="og:title" content="{e(title)}"><meta property="og:url" content="{SITE_URL}/{r.lang}/plot/{slug}/">'
          f'<meta property="og:description" content="{e(text)}">'
          f'<meta property="og:image" content="{SITE_URL}/{"og-ru" if r.lang == "ru" else "og"}.png">')
    head = r.head(f"{title} — Vestomat", f"{slug}/", theme_page.search_tags(r, slug, text) + og, index=True)
    page = f"""{head}
<a class="back" href="/{r.lang}/arhiv/">← {L["arhiv"]}</a>
<h1>{e(title)}</h1>
<p class="meta">{meta}</p>
{about}
{f'<p class="meta indays">{L["in_days"]} {in_days}</p>' if in_days else ""}
{theme_page.balance(r, per_camp)}
<div class="narrow">{rows}</div>
{everything}
</div>{r.script}{COUNTER}</body></html>"""
    for inline, tag in shared.items():
        page = page.replace(inline, tag)
    return page


def _sitemap(updated: dict[str, str]) -> None:
    """Карта сайта тем: адрес → когда обновлялась. О ней поисковики узнают из static/robots.txt."""
    urls = []
    for slug, when in sorted(updated.items(), key=lambda x: x[1], reverse=True):
        address = {lang: f"{SITE_URL}/{lang}/plot/{slug}/" for lang in ("sr", "ru")}
        links = "".join(f'<xhtml:link rel="alternate" hreflang="{lang}" href="{u}"/>' for lang, u in address.items())
        urls += [f"<url><loc>{u}</loc><lastmod>{when}</lastmod>{links}</url>" for u in address.values()]
    SITEMAP.write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
                       f'xmlns:xhtml="http://www.w3.org/1999/xhtml">{"".join(urls[:50000])}</urlset>\n', "utf-8")
