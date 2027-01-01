"""Разбор лент (build.py): то, на чём ленты уже ломались."""
from datetime import date, datetime, timedelta, timezone

import pytest

from vestomat import build


def rss(*items: str) -> bytes:
    return ('<?xml version="1.0" encoding="UTF-8"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>'
            + "".join(f"<item>{i}</item>" for i in items) + "</channel></rss>").encode()


def item(n: int, title: str = "", when: str = "Wed, 30 Dec 2026 10:00:00 +0100", extra: str = "") -> str:
    return f"<title>{title or f'Vest broj {n}'}</title><link>https://a.rs/{n}</link><pubDate>{when}</pubDate>{extra}"


SOURCE = {"name": "A", "site": "https://a.rs", "feed": "https://a.rs/feed"}


def collect(monkeypatch, data, previous=None, **source):
    def fetch(url, *args):
        if isinstance(data, Exception):
            raise data
        return data

    monkeypatch.setattr(build, "fetch", fetch)
    return build.collect({**SOURCE, **source}, {"id": "state"}, {SOURCE["feed"]: previous} if previous else {}, set())


def test_rss_item():
    got, = build.parse_feed(rss(item(1, "Vlada &amp;amp; Skupština", extra=(
        "<description>&lt;p&gt;Ministar je danas izjavio da će zakon biti usvojen.&lt;/p&gt; [&amp;hellip;]</description>"
        "<category>Politika</category><dc:creator>redakcija@a.rs (Ana Anić)</dc:creator>"))))
    assert got == {"title": "Vlada & Skupština", "url": "https://a.rs/1", "date": "2026-12-30T09:00:00+00:00",
                   "summary": "Ministar je danas izjavio da će zakon biti usvojen.", "categories": ["Politika"], "author": "Ana Anić"}


def test_atom_and_broken_bytes():
    data = b"""\n\n<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Vest\x0b</title>
        <link rel="self" href="https://a.rs/self"/><link href="https://a.rs/1"/><updated>2026-12-30T10:00:00Z</updated></entry></feed>"""
    got, = build.parse_feed(data)
    assert (got["title"], got["url"], got["date"]) == ("Vest", "https://a.rs/1", "2026-12-30T10:00:00+00:00")


@pytest.mark.parametrize("text, expected", [
    ("пон, 02 нов 2026 12:52:26 +0100", "2026-11-02T11:52:26+00:00"),  # Alo.rs
    ("Mon, 02 Nov 2026 11:52:26 GMT", "2026-11-02T11:52:26+00:00"),
    ("2026-07-02T12:00:00", "2026-07-02T10:00:00+00:00"),  # без пояса — белградское время, летом +2
])
def test_dates(text, expected):
    assert build.parse_date(text).isoformat() == expected


def test_bad_date():
    assert build.parse_date("juče") is None and build.parse_date("") is None


def test_cut_summary():
    assert build.tidy_summary("Iza Ekrana 137") == ""  # рубрика, а не подводка
    cut = "reč " * 36 + "nedovrš"
    assert build.tidy_summary(cut) == ("reč " * 36).strip() + "…"
    whole = "Rečenica koja se lepo završava. " * 5
    assert build.tidy_summary(whole.strip()) == whole.strip()


def test_english_is_not_serbian():
    assert build.looks_english("The government says it will not resign")
    assert not build.looks_english("Vlada usvojila predlog zakona")
    assert not build.looks_english("Vučić: The end za opoziciju, kaže")


def test_trends_sorted_by_traffic():
    def one(query, traffic):
        return (f"<item><title>{query}</title><ht:approx_traffic>{traffic}</ht:approx_traffic><ht:news_item><ht:news_item_title>Vest"
                f"</ht:news_item_title><ht:news_item_url>https://a.rs/{traffic}</ht:news_item_url></ht:news_item></item>")
    data = f'<rss xmlns:ht="https://trends.google.com/trending/rss"><channel>{one("zvezda", "1000+")}{one("kurs", "5000+")}</channel></rss>'
    assert [i["title"] for i in build.parse_trends(data.encode())] == ["Kurs", "Zvezda"]


def test_collect_filters_and_order(monkeypatch):
    r = collect(monkeypatch, rss(
        item(1, "Stara vest", "Wed, 30 Dec 2026 08:00:00 +0100"), item(2, "Nova vest"),
        item(3, "Нова вест"),  # та же новость кириллицей
        item(4, "Horoskop za danas"), item(5, "Sportska vest", extra="<category>Sport</category>"),
        "<title>Opasna veza</title><link>javascript:alert(1)</link>",
        "<title>Zvezde</title><link>https://a.rs/zabava/6</link>"),
        exclude=["/zabava/"], exclude_category=["sport"], exclude_title=["horoskop"])
    assert r["error"] is None
    assert [i["title"] for i in r["items"]] == ["Nova vest", "Stara vest"]


OLD = {"items": [{"title": "Prošla vest", "url": "https://a.rs/0", "date": "2026-12-30T09:00:00+00:00"}], "fetched": "2026-12-30T09:05:00+00:00"}


@pytest.mark.parametrize("data", [OSError("HTTP Error 415"), b"<rss><channel><item></rss>", rss(),
                                  rss(item(1, "Bajata", "Wed, 30 Dec 2026 02:00:00 +0100"))],
                         ids=["не открылась", "битый XML", "пустая", "откатилась назад"])
def test_broken_feed_keeps_previous_news(monkeypatch, data):
    r = collect(monkeypatch, data, OLD)
    assert r["error"] and r["stale"] and r["items"] == OLD["items"] and r["fetched"] == OLD["fetched"]


def test_archive_remembers(monkeypatch, tmp_path):
    monkeypatch.setattr(build, "ARCHIVE_FILE", tmp_path / "cache" / "archive.json")
    src = {"name": "A", "feed": "f", "section": "state", "lang": "sr",
           "items": [{"title": "HITNO: Požar", "url": "u", "date": None, "ru": {"title": "Пожар", "summary": ""}, "what": "Пожар"}]}
    first = build.update_archive([src], {"f"})["u"]
    src["items"] = [{"title": "Požar ugašen", "url": "u", "date": None}]
    second = build.update_archive([src], {"f"})["u"]
    assert second["seen"] == first["seen"] and second["marker"] == "HITNO" and second["what"] == "Пожар"
    assert [t["title"] for t in second["titles"]] == ["HITNO: Požar"]


def test_holidays():
    assert build.orthodox_easter(2026) == date(2026, 4, 12) and build.orthodox_easter(2027) == date(2027, 5, 2)
    assert build.is_day_off(date(2026, 4, 10)) and build.is_day_off(date(2026, 4, 13))  # Страстная пятница и понедельник
    assert build.is_day_off(date(2026, 2, 17))  # 15.02.2026 — воскресенье, 16-е и так праздник
    assert not build.is_day_off(date(2026, 12, 30))


def test_feed_watchdog():
    now = datetime.now(timezone.utc)
    ago = lambda h: (now - timedelta(hours=h)).isoformat()
    feed = lambda name, newest, **kw: {"name": name, "site": "s", "feed": name, "error": None, "fetched": ago(0),
                                       "items": [{"title": "t", "date": ago(newest)}, {"title": "t", "date": ago(newest + 1)}], **kw}
    results = [feed("живая", 1), feed("молчит", 24 * 9), feed("падает", 1, error="415", fetched=ago(60)), feed("упала", 1, error="415", fetched=ago(3))]
    problems, resting = build.watch_feeds([({}, {})] * 4, results)
    assert [(p["name"], p["kind"]) for p in problems] == [("молчит", "silent"), ("падает", "broken")] and not resting


def test_sources_file():
    """sources.json: опечатка в нём ломает сборку или прячет издание."""
    import json
    config = json.loads(build.SOURCES.read_text("utf-8"))
    sources = [s for sec in config["sections"] for s in sec["sources"]]
    for s in sources:
        assert s["name"] and s["site"].startswith("https://") and s["feed"].startswith("http"), s
    for field in ("name", "feed"):
        values = [s[field] for s in sources]
        assert len(values) == len(set(values)), f"повторы в {field}"
    assert {s["id"] for s in build.section_meta(config)} >= set(build.CAMPS)
    template = build.TEMPLATE.read_text("utf-8")
    assert not [s["id"] for s in config["sections"] if f"--c-{s['id']}:" not in template], "у раздела нет цвета в template.html"
