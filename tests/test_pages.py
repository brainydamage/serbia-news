"""Страницы тем: что на них видно, куда ведут ссылки и старые адреса."""
import json
import re

import pytest

from vestomat import stories, theme_card
from vestomat.themes import archive, archive_pages, episodes, pages, past_pages, theme_page
from vestomat.themes.reader import News, Reader
from vestomat.themes.reader_texts import READER

NOW = "2026-12-30T10:00:00+00:00"


def add(state, sid, url, source, section="state", at="2026-12-30T09:00:00+00:00", title=None):
    title = title or f"Вест {url}"
    stories._add(state, sid, url, {"title": title, "what": title, "source": source, "section": section, "kind": "event",
                                   "entities": [], "ru": {"title": f"Новость {url}"}}, "join", NOW)
    state["items"][url] |= {"published": at, "orig": title, "title": f"Новость {url}"}


@pytest.fixture
def state():
    """s0 — большая тема с адресом-словом, пишут государственные и близкие к власти; s1 — небольшая, только государственные."""
    state = stories.new_state() | {"built": NOW, "slugs": {"s0": "pozar"}, "names": {"s0": "Пожар", "s1": "Дороги"},
                                   "sr_heads": {"Пожар": "Požar", "Дороги": "Putevi"}}
    for _ in range(2):
        stories._start(state, NOW)
    add(state, "s0", "a1", "RTS", at="2026-12-28T09:00:00+00:00")
    add(state, "s0", "a2", "Informer", "progov", at="2026-12-29T09:00:00+00:00")
    add(state, "s0", "a3", "Tanjug", at="2026-12-29T23:30:00+00:00")  # в Белграде — уже 30-е
    add(state, "s1", "b1", "RTS")
    add(state, "s1", "b2", "Tanjug")
    return state


@pytest.fixture
def site(tmp_path, monkeypatch):
    for lang in READER:
        monkeypatch.setitem(READER[lang], "dir", tmp_path / lang / "plot")
    monkeypatch.setattr(theme_card, "render", lambda *a, **kw: True)
    return tmp_path


def reader(state, lang="ru", archive=None):
    return Reader(News(state, archive or {}, NOW), lang)


def themes(r):
    return [theme_page.theme_of(r, {}, sid, k) for k, sid in enumerate(("s0", "s1"), 1)]


def text(html):
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def view(page, name):
    """Часть страницы темы: eps — по сюжетам, time — по времени, camps — по сторонам."""
    return page.split(f'<div data-view="{name}"')[1].split('<div data-view="')[0].split('<nav class="nav">')[0]


def test_silent_side_is_shown_as_silent(state):
    r = reader(state)
    fire, roads = themes(r)
    page = theme_page.page(r, fire, "", "", "")
    independent = r.camp_names["independent"]
    assert f"{independent}: не писали" in text(view(page, "camps"))
    assert f"{r.camp_names['state']}: не писали" not in text(page)
    chips = re.search(r'<nav class="chips".*?</nav>', page)[0]
    assert 'data-s="progov"' in chips and 'data-s="independent"' not in chips  # молчавшую не нажать
    assert 'class="cov"' not in page
    one_side = theme_page.page(r, roads, "", "", "")  # фильтровать нечего — вместо кнопок «Писали»
    assert 'class="chips"' not in one_side and f"{independent}: не писали" in text(re.search(r'<p class="cov">.*?</p>', one_side)[0])


def test_news_go_by_belgrade_days_newest_first(state):
    r = reader(state)
    shown = view(theme_page.page(r, themes(r)[0], "", "", ""), "time")
    assert re.findall(r'<h3 class="group">([^<]+)</h3>|<a class="head" href="([^"]+)"', shown) == [
        ("Среда, 30 декабря", ""), ("", "a3"), ("Вторник, 29 декабря", ""), ("", "a2"), ("Понедельник, 28 декабря", ""), ("", "a1")]


def test_headlines_by_language(state):
    for lang, title, news in (("sr", "Požar", "Вест a1"), ("ru", "Пожар", "Новость a1")):
        r = reader(state, lang)
        page = theme_page.page(r, themes(r)[0], "", "", "")
        assert f"<h1>{title}</h1>" in page and news in text(view(page, "time"))


def test_big_theme_opens_by_episodes(state, monkeypatch):
    monkeypatch.setattr(episodes, "EPISODES_FROM", 3)
    n = [state["items"][u]["n"] for u in ("a1", "a2")]
    state["episodes"] = {"s0": {"eps": [{"ru": "Начало", "sr": "Početak", "ns": n}]}}
    r = reader(state)
    page = theme_page.page(r, themes(r)[0], "", "", "")
    shown = view(page, "eps")
    assert re.findall(r'<h3 class="ep-t">([^<]+)', shown)[0] == "Начало" and shown.count('<section class="ep"') == 2
    assert "28.12.–29.12." in shown and set(re.findall(r'class="head" href="([^"]+)"', shown)) == {"a1", "a2", "a3"}
    assert ' class="narrow" hidden>' in page and 'data-show="eps" aria-pressed="true"' in page
    assert 'data-show="eps"' not in theme_page.page(r, themes(r)[1], "", "", "")


def test_long_side_is_folded(state):
    for k in range(theme_page.SR_CAMP_FIRST):
        add(state, "s1", f"c{k}", "RTS")
    r = reader(state)
    camps = view(theme_page.page(r, themes(r)[1], "", "", ""), "camps")
    open_, folded = camps.split("<details")
    assert open_.count('class="item"') == theme_page.SR_CAMP_FIRST and folded.count('class="item"') == 2
    assert "Ещё 2 новости" in text(camps)


def test_old_address_leads_to_the_new_one(state, site):
    r = reader(state)
    pages._write_themes(r, themes(r))
    old = (site / "ru/plot/s0/index.html").read_text("utf-8")
    assert 'content="0;url=https://vestomat.rs/ru/plot/pozar/"' in old and "og:image" in old and "noindex" in old
    assert "<h1>Дороги</h1>" in (site / "ru/plot/s1/index.html").read_text("utf-8")  # адреса-слова ещё нет
    hub = (site / "ru/plot/index.html").read_text("utf-8")
    assert 'href="pozar/"' in hub and 'href="s1/"' in hub and "noindex" not in hub
    fire = (site / "ru/plot/pozar/index.html").read_text("utf-8")
    assert "noindex" in fire and 'href="/sr/plot/pozar/">' in fire  # другой язык — та же тема
    assert 'href="/ru/plot/pozar/" aria-current="page"' in fire
    assert re.search(r'<nav class="nav">(.*?)</nav>', fire)[1] == '<span></span><a href="../s1/">Следующая тема →</a>'


def test_foreign_markup_stays_text(state, site):
    bad = '</script><script>alert("1")</script>'
    add(state, "s1", 'https://x.rs/?a=1&b="2"', "<b>RTS</b>", title=bad)
    state["names"]["s1"] = state["sr_heads"][bad] = bad
    r = reader(state, "sr", {'https://x.rs/?a=1&b="2"': {"title": bad, "summary": bad}})
    pages._write_themes(r, themes(r))
    for name in ("index.html", "s1/index.html"):
        html = (site / "sr/plot" / name).read_text("utf-8")
        start = html.index('{"lang": "sr", "items"')
        end = html.index("</script>", start)
        around = html[:start] + html[end:]  # внутри данных тег безвреден
        assert "<script>alert(" not in around and "<b>RTS</b>" not in around
        data = json.JSONDecoder().raw_decode(html[start:end])[0]
        assert data["items"]['https://x.rs/?a=1&b="2"']["summary"] == bad


@pytest.fixture
def big(state, monkeypatch):
    """s0 из 1000 новостей двух сторон: первые 600 — эпизод «Начало», остальные — «Другое»."""
    for k in range(997):
        add(state, "s0", f"https://x.rs/{k}", f"Издание {k % 7}", ("state", "progov")[k % 2],
            at=f"2026-12-{10 + k // 100:02}T{k % 24:02}:00:00+00:00")
    n = [state["items"][u]["n"] for u in state["stories"]["s0"]["urls"][:600]]
    state["episodes"] = {"s0": {"eps": [{"ru": "Начало", "sr": "Početak", "ns": n}]}}
    return state


def test_big_theme_page_does_not_grow_with_the_theme(big, site):
    def size():
        r = reader(big)
        pages._write_themes(r, themes(r))
        return len((site / "ru/plot/pozar/index.html").read_bytes())
    before = size()
    for k in range(2000):
        add(big, "s0", f"https://y.rs/{k}", "RTS", at=f"2026-12-15T{k % 24:02}:00:00+00:00")
    assert abs(size() - before) < 2000
    assert not (site / "ru/plot/s1/news.json").exists()  # небольшая тема — вся на странице


def test_big_theme_loses_no_news(big, site):
    archive = {"https://x.rs/5": {"title": "Вест https://x.rs/5", "summary": "Подводка", "ru": {"title": "Перевод"}}}
    for lang in READER:
        r = reader(big, lang, archive)
        fire = themes(r)[0]
        pages._write_themes(r, themes(r))
        data = json.loads((site / lang / "plot/pozar/news.json").read_text("utf-8"))
        assert [n[0] for n in data["news"]] == fire.news and len(fire.news) == 1000
        members = {u: k for k, (_, urls) in enumerate(fire.eps) for u in urls}
        for url, title, source, day, when, section, ep, plate in data["news"]:
            it = big["items"][url]
            assert (title, data["sources"][source], data["sections"][section]) == (r.title(url), it["source"], it["section"])
            assert (when, data["days"][day], ep) == (it["published"], r.day_name(when), members[url])
            # плашка, как её соберёт big-theme.js, — та же, что у новости на странице
            assert {"title": title, "lang": "sr", "src": it["source"], **(plate or {})} == r.plate(url)


def test_big_theme_shows_fresh_news_and_counts_the_rest(big):
    r = reader(big)
    fire = themes(r)[0]
    page = theme_page.page(r, fire, "", "", "")
    lists = re.findall(r'<div data-list="([^"]+)">(.*?)</div><button class="ep-more" type="button" data-n="(\d+)">', page, re.S)
    shown = {key: re.findall(r'class="head" href="([^"]+)"', html) for key, html, _ in lists}
    left = {key: int(n) for key, _, n in lists}
    assert set(shown) == {"time", "c:state", "c:progov", "e:0", "e:1"}
    assert shown["time"] == fire.news[:theme_page.PORTION] and left["time"] == 800
    for key, urls in shown.items():
        every = [u for u in fire.news if key == "time" or key == f"c:{big['items'][u]['section']}"
                 or (key[0] == "e" and u in fire.eps[int(key[2:])][1])]
        assert urls == every[:len(urls)] and len(urls) + left[key] == len(every)
    assert page.index("window.big =") < page.index("function layoutEps")  # остальные скрипты смотрят, есть ли window.big


def test_plate_has_only_what_the_page_needs(state, monkeypatch):
    archive = {u: {"title": f"Вест {u}", "ru": {"title": "Перевод", "summary": "Подводка"}} for u in ("a1", "a2")}
    for lang, a1, a2 in (("ru", archive["a1"]["ru"], archive["a2"]["ru"]), ("sr", {"title": "Перевод"}, None)):
        r = reader(state, lang, archive)
        r.news.texts = {"a1": {"tx": 1}}  # текст статьи есть только у a1
        assert (r.plate("a1").get("ru"), r.plate("a2").get("ru")) == (a1, a2)
        assert r.plate("a1")["tx"] == 1 and "tx" not in r.plate("a2")


def test_front_page_data(state):
    r = reader(state, "sr")
    fire = pages._for_main(r.news, themes(r)[0], 2)
    assert fire["title"] == {"sr": "Požar", "ru": "Пожар"} and fire["slug"] == "pozar" and fire["shift"] == 2
    assert fire["wrote"] == [c for c in r.news.core if c in ("state", "progov")]
    assert [(i["url"], i["sr"], i["ru"]) for i in fire["items"]] == [(u, f"Вест {u}", f"Новость {u}") for u in ("a3", "a2", "a1")]


def record(sid, slug, outlets, summary=None, **more):
    news = [[f"2026-12-{10 + k % 5:02}T09:0{k % 10}:00+00:00", f"Издание {k % outlets}", ("state", "progov", "independent")[k % 3],
             f"Новость <{k}>", f"Vest {k}", f"https://x.rs/{k}?a=1&b={k}"] for k in range(30)]
    return {"sid": sid, "slug": slug, "ru": f"Тема {slug}", "sr": f"Tema {slug}", "updated": "2026-12-14T09:00:00+00:00",
            "days": ["2026-12-12"], "news": sorted(news), **({"summary": summary} if summary else {"live": True}), **more}


@pytest.fixture
def past(state, site, monkeypatch):
    """Архив на сайте: темы из топа, ушедшие большая и мелкая, ещё живая, закрытая по просьбе, влитые и без адреса."""
    arhiv = site / "arhiv"
    (arhiv / "t").mkdir(parents=True)
    records = {"pozar": record("s0", "pozar", 20), "s0": {"see": "pozar"},
               "velika": record("s2", "velika", 12, {"ru": "Суть «раз». Других подробностей в новостях темы нет.", "sr": "Suština."}),
               "mala": record("s3", "mala", 9, {"ru": "Мелочь.", "sr": "Sitnica."}), "ziva": record("s4", "ziva", 10),
               "zatvorena": record("s5", "zatvorena", 20), "s6": record("s6", "s6", 20), "s2": {"see": "velika"},
               "stara": {"to": "s9", "sid": "s8"}, "s9": {"to": "velika", "sid": "s9"}, "u-maloj": {"to": "mala", "sid": "s7"},
               "u-pozar": {"to": "s0", "sid": "s10"}, "krug": {"to": "krug2"}, "krug2": {"to": "krug"}}
    for key, data in records.items():
        (arhiv / "t" / f"{key}.json").write_text(json.dumps(data), "utf-8")
    monkeypatch.setattr(past_pages, "ARHIV_SITE", arhiv)
    monkeypatch.setattr(past_pages, "ROOT", site)
    monkeypatch.setattr(past_pages, "SITEMAP", site / "sitemap-themes.xml")
    monkeypatch.setattr(theme_page, "CLOSED", {"s5"})
    readers = [reader(state, lang) for lang in ("sr", "ru")]
    top = themes(readers[0])
    top[0].outlets = 10
    assert past_pages.write_past(readers, top) == {"velika", "ziva"}
    return site


def test_past_theme_keeps_its_address(past):
    assert {p.parent.name for p in (past / "ru/plot").glob("*/index.html")} == {"velika", "ziva", "stara", "u-pozar"}
    page = (past / "ru/plot/velika/index.html").read_text("utf-8")
    assert "<h1>Тема velika</h1>" in page and "noindex" not in page and "Итог написан ИИ" in page and "mailto:kontakt@vestomat.rs" in page
    assert '<p class="sum">Суть «раз».</p>' in page and '<meta name="description" content="Суть «раз».">' in page
    assert '<link rel="canonical" href="https://vestomat.rs/ru/plot/velika/">' in page
    for lang in ("sr", "ru"):
        assert f'hreflang="{lang}" href="https://vestomat.rs/{lang}/plot/velika/"' in page
    assert page.count('class="item"') == past_pages.PAST_NEWS and "Новость &lt;" in page and "Новость <" not in page
    assert 'href="/ru/arhiv/tema/#velika">Все 30 новостей →' in page and 'href="/ru/arhiv/2026-12-12/">12.12.' in page
    days = re.findall(r'<h3 class="group">\D+(\d+)', page)
    assert days == sorted(set(days), reverse=True)
    serbian = (past / "sr/plot/velika/index.html").read_text("utf-8")
    assert "<h1>Tema velika</h1>" in serbian and ">Vest " not in serbian.split("<h1>")[0] and "Vest 29" in serbian and "Новость" not in serbian


def test_past_page_is_light(past):
    page = (past / "ru/plot/velika/index.html").read_text("utf-8")
    assert "<style>" not in page and "<script>" not in page and len(page.encode()) < 20_000
    for address in re.findall(r'(?:href|src)="/(ru/arhiv/[a-z]+\.(?:css|js))\?v=', page):
        assert (past / "site" / address).stat().st_size > 1000
    assert page.index("winter.js") < page.index("<header") < page.index("page.js")


def test_live_theme_outside_the_top(past):
    page = (past / "ru/plot/ziva/index.html").read_text("utf-8")
    assert READER["ru"]["live"] in page and "Итог написан" not in page
    assert '<meta name="description" content="Как об этом пишут в Сербии: 10 изданий, 30 новостей. Писали:' in page


def test_merged_theme_leads_to_the_last_one(past):
    for key, target in (("stara", "velika"), ("u-pozar", "pozar")):
        page = (past / "sr/plot" / key / "index.html").read_text("utf-8")
        assert f'content="0;url=https://vestomat.rs/sr/plot/{target}/"' in page and "noindex" not in page


def test_themes_sitemap(past):
    text_ = (past / "sitemap-themes.xml").read_text("utf-8")
    places = re.findall(r"<loc>https://vestomat.rs/(\w\w)/plot/([^/]+)/</loc><lastmod>", text_)
    assert sorted(places) == [(lang, slug) for lang in ("ru", "sr") for slug in ("pozar", "velika", "ziva")]
    assert "sitemap-themes.xml" in (archive.ROOT / "static/robots.txt").read_text("utf-8")


def test_big_live_theme_is_open_to_search(state):
    r = reader(state)
    fire, roads = themes(r)
    fire.outlets = roads.outlets = theme_page.OPEN_FROM
    page = theme_page.page(r, fire, "<og>", "", "")
    assert "noindex" not in page and 'rel="canonical" href="https://vestomat.rs/ru/plot/pozar/"' in page and "<og>" in page
    assert "noindex" in theme_page.page(r, roads, "", "", "")  # адреса-слова ещё нет
    fire.outlets -= 1
    small = theme_page.page(r, fire, "", "", "")
    assert "noindex" in small and "canonical" not in small


@pytest.mark.parametrize(("was", "now"), [
    ("Пожар в Нише. Других подробностей в новостях темы нет.", "Пожар в Нише."),
    ("Пожар в Нише. Двое ранены; других подробностей в новостях темы нет.", "Пожар в Нише. Двое ранены."),
    ("Požar u Nišu. Vesti o ovoj temi se na tome završavaju.", "Požar u Nišu."),
    ("Požar u Nišu. Dvoje je povređeno, a drugih detalja u vestima nema.", "Požar u Nišu. Dvoje je povređeno."),
    ("Обвинили министра. Подтверждения его слов в новостях нет.", "Обвинили министра. Подтверждения его слов в новостях нет."),
    ("Суд отложил дело. По последним новостям, заседание назначено на март.", "Суд отложил дело. По последним новостям, заседание назначено на март."),
    ("Других подробностей в новостях темы нет.", "Других подробностей в новостях темы нет.")])
def test_summary_without_words_about_news(was, now):
    assert archive.tidy_summary(was) == now


def test_archive_leads_to_the_lasting_page(state, site, monkeypatch):
    monkeypatch.setattr(archive_pages, "ROOT", site)
    day = lambda sid, slug: {"sid": sid, "slug": slug, "ru": slug, "sr": slug, "news": 1, "outlets": 1}
    days = [{"day": "2026-12-12", "themes": [day("s0", "pozar"), day("s77", "velika"), day("s78", "mala")]}]
    archive_pages.arhiv_pages(reader(state), ["s0", "s1"], days, {"velika"})
    page = (site / "site/ru/arhiv/2026-12-12/index.html").read_text("utf-8")
    assert re.findall(r'<span class="rank">\d</span><div><a href="([^"]+)"', page) == [
        "/ru/plot/pozar/", "/ru/plot/velika/", "/ru/arhiv/tema/#mala"]
