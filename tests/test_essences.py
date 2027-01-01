"""Тексты статей для описаний (essences.py): у каких новостей берём, когда повторяем, что уходит в worker."""
import json

import pytest
from freezegun import freeze_time

from vestomat import essences
from vestomat import translate as T

AT = "2026-12-30 10:00:00"


def news(name: str, **kw) -> dict:
    return {"url": f"https://a.rs/{name}", "title": f"Vest {name}", "date": "2026-12-30T09:00:00+00:00", "ru": {"title": f"Новость {name}"}, **kw}


class Site:
    """Сборка: pages — что отвечают сайты (текст, None — не та статья, ошибка), sent — пачки, ушедшие в worker."""
    def __init__(self, monkeypatch, tmp_path):
        self.file, self.pages, self.asked, self.sent, self.accepts = tmp_path / "cache" / "articles.json", {}, [], [], True
        monkeypatch.setattr(essences, "STATE_FILE", self.file)
        monkeypatch.setenv("REPORTS_URL", "https://worker.test/reports")
        monkeypatch.setattr(essences, "article", self.article)
        monkeypatch.setattr(T, "reports_api", self.api)

    def article(self, item):
        name = item["url"].rsplit("/", 1)[1]
        self.asked.append(name)
        answer = self.pages.get(name, f"Tekst {name}")
        if isinstance(answer, Exception):
            raise answer
        return answer

    def api(self, data, path):
        assert path == "texts"
        self.sent.append(data)
        return {"ok": True} if self.accepts else None

    def build(self, *items, at=AT) -> list:
        """Одна сборка: о каких новостях спросили сайты. Номера пачек — у самих новостей."""
        self.asked = []
        for i in items:
            i.pop("tx", None)
        with freeze_time(at):
            essences.attach([{"items": list(items)}])
        return sorted(self.asked)

    def state(self) -> dict:
        return json.loads(self.file.read_text("utf-8"))


@pytest.fixture
def site(monkeypatch, tmp_path):
    site = Site(monkeypatch, tmp_path)
    site.build()  # первая сборка с пустой лентой: дальше всё новое
    return site


def test_first_build_leaves_old_news_alone(monkeypatch, tmp_path):
    site, old = Site(monkeypatch, tmp_path), news("old")
    assert site.build(old) == [] and "tx" not in old
    fresh = news("fresh")
    assert site.build(old, fresh) == ["fresh"]
    assert fresh["tx"] == "261230100000" and "tx" not in old


def test_text_is_taken_once(site):
    a = news("a")
    assert site.build(a) == ["a"]
    assert site.build(a, at="2026-12-30 10:15:00") == [] and a["tx"] == "261230100000"
    assert len(site.sent) == 1 and site.sent[0]["id"] == a["tx"] and list(site.sent[0]["items"]) == [a["url"]]


def test_only_translated_news_with_own_page(site):
    plain = news("plain")
    del plain["ru"]
    google = news("g", url="https://news.google.com/rss/articles/1")
    assert site.build(plain, google) == [] and site.sent == []


def test_failed_page_is_tried_twice(site):
    a, b, good = news("a"), news("b"), news("good")
    site.pages = {"a": None, "b": OSError("403")}
    assert site.build(a, b, good) == ["a", "b", "good"] and "tx" not in a and good["tx"]
    assert site.build(a, b, good) == ["a", "b"]
    assert site.build(a, b, good) == []


def test_worker_refused_the_batch(site):
    """Пачка не ушла — это не вина статьи: пробуем, пока worker не примет."""
    a = news("a")
    site.accepts = False
    for _ in range(3):
        assert site.build(a) == ["a"] and "tx" not in a
    site.accepts = True
    assert site.build(a) == ["a"] and a["tx"]


def test_newest_first_and_not_all_at_once(site, monkeypatch):
    monkeypatch.setattr(essences, "MAX_PER_BUILD", 2)
    items = [news(str(n), date=f"2026-12-30T0{n}:00:00+00:00") for n in range(4)]
    assert [site.build(*items) for _ in range(3)] == [["2", "3"], ["0", "1"], []]


def test_state_forgets_news_gone_from_feeds(site):
    a, b = news("a"), news("b")
    site.build(a, b)
    site.build(b, at="2027-01-03 10:00:00")
    assert a["url"] in site.state()  # могла просто выпасть из ленты на время
    site.build(b, at="2027-01-05 10:00:00")
    assert set(site.state()) == {essences.BASELINE, b["url"]}
    site.build(at="2027-01-08 10:00:00")
    assert b["url"] in site.state()  # срок — от последней встречи, а не от первой


def test_error_does_not_break_the_build(site, monkeypatch, capsys):
    monkeypatch.setattr(essences, "attach", lambda results: 1 / 0)
    essences.safe_attach([])
    assert "Суть пропущена: ZeroDivisionError" in capsys.readouterr().err


def test_article_is_checked_and_capped(monkeypatch):
    from vestomat import article_text
    answer = {"ok": True, "text": "Prva rečenica. " * 1000}
    monkeypatch.setattr(essences, "fetch_page", lambda url: b"<html>")
    monkeypatch.setattr(article_text, "extract", lambda raw, title, summary: answer)
    assert len(essences.article(news("a"))) <= essences.TEXT_CAP
    answer["ok"] = False
    assert essences.article(news("a")) is None


def test_cap():
    assert essences.cap("Kratko.") == "Kratko."
    assert essences.cap("a" * 70 + "\n" + "b" * 70, 100) == "a" * 70
    assert essences.cap("Uvod\n" + "Jedna rečenica je ovde. " * 9, 100) == "Uvod\n" + ("Jedna rečenica je ovde. " * 3).strip()
    assert essences.cap("Jedna rečenica je ovde. " * 4 + "Druga je predugačka za kraj", 100) == ("Jedna rečenica je ovde. " * 4).strip()
    assert essences.cap("reč " * 50, 30) == "reč reč reč reč reč reč reč"


def test_question_for_the_model(monkeypatch):
    monkeypatch.setattr(T, "glossary_for", lambda item: [{"sr": "Prva iskra", "ru": "Прва искра"}] if "Prva iskra" in item["summary"] else [])
    monkeypatch.setattr(T, "caps_surnames", lambda item: {})
    got = essences.user_message(news("a", summary="Uvod"), "Tekst o fabrici Prva iskra")
    assert got["text"] == "Tekst o fabrici Prva iskra"  # текст один на оба языка
    assert got["ru"].startswith("Глоссарий для этой статьи:\n- Prva iskra — ") and "Заголовок на сайте: Новость a" in got["ru"]
    assert got["sr"].startswith("Naslov: Vest a\nUvod iz feeda: Uvod") and "Глоссарий" not in got["sr"]
    assert "(нет)" in essences.user_message(news("b"), "x")["ru"]
