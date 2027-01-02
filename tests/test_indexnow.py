"""Уведомления поисковикам: что и когда отправляем. Сети здесь нет."""
import json
from contextlib import nullcontext
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from vestomat import indexnow

QUIET, SIXTH_HOUR = (datetime(2027, 1, 2, h, 5, tzinfo=timezone.utc) for h in (7, 6))


def sitemap(*slugs):
    return "<urlset>" + "".join(f"<url><loc>https://vestomat.rs/ru/plot/{s}/</loc></url>" for s in slugs) + "</urlset>"


@pytest.fixture
def sent(tmp_path, monkeypatch):
    """Список отправленных запросов; карта на сайте — с темой a, новая — с a и b."""
    for name, text in (("LIVE", sitemap("a")), ("SITEMAP", sitemap("b", "a"))):
        monkeypatch.setattr(indexnow, name, tmp_path / f"{name}.xml")
        (tmp_path / f"{name}.xml").write_text(text, "utf-8")
    requests = []

    def urlopen(request, timeout):
        requests.append(json.loads(request.data))
        return nullcontext(SimpleNamespace(status=200))

    monkeypatch.setattr(indexnow.urllib.request, "urlopen", urlopen)
    return requests


def test_only_new_themes_are_sent(sent):
    indexnow.send(QUIET, "workflow_dispatch")
    assert [r["urlList"] for r in sent] == [["https://vestomat.rs/ru/plot/b/"]]
    assert sent[0]["host"] == "vestomat.rs" and (indexnow.ROOT / "static" / f"{sent[0]['key']}.txt").read_text("utf-8").strip() == sent[0]["key"]


def test_nothing_new_nothing_sent(sent):
    indexnow.LIVE.write_text(sitemap("a", "b"), "utf-8")
    indexnow.send(QUIET, "workflow_dispatch")
    assert sent == []


@pytest.mark.parametrize("live", [None, "", "<html>404</html>"])
def test_without_the_old_sitemap_themes_wait(sent, live):
    indexnow.LIVE.unlink() if live is None else indexnow.LIVE.write_text(live, "utf-8")
    indexnow.send(QUIET, "workflow_dispatch")
    assert sent == []


@pytest.mark.parametrize(("now", "event"), [(SIXTH_HOUR, "workflow_dispatch"), (QUIET, "push")])
def test_main_pages_on_push_and_every_six_hours(sent, now, event):
    indexnow.send(now, event)
    assert sent[0]["urlList"] == [*indexnow.MAIN, "https://vestomat.rs/ru/plot/b/"]
    assert not indexnow.main_due(SIXTH_HOUR.replace(minute=20), "workflow_dispatch")
