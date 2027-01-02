"""Сборка целиком, две подряд, в копии репозитория: ленты → перевод → темы → страницы (fake_build.py)."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def build(copy: Path, at: str, mode: str, clean: bool = True, **env) -> str:
    run = subprocess.run([sys.executable, copy / "tests" / "fake_build.py", at, mode], cwd=copy, capture_output=True, text=True, timeout=120,
                         env={**os.environ, **env})
    assert run.returncode == 0, run.stderr[-3000:]
    assert not clean or "Traceback" not in run.stderr, run.stderr[-3000:]  # ошибка в темах сборку не роняет, только пишет в лог
    return run.stderr


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    copy = tmp_path_factory.mktemp("repo")
    for path in ROOT.glob("*.json"):
        shutil.copy(path, copy)
    for name in ("static", "fonts", "tests", "vestomat"):
        shutil.copytree(ROOT / name, copy / name, ignore=shutil.ignore_patterns("__pycache__"))
    (copy / "commands").mkdir()
    (copy / "commands/stories-commands.json").write_text('{"commands": []}')
    for name in ("t", "dni"):
        (copy / "arhiv" / name).mkdir(parents=True)
    build(copy, "2026-12-30 10:00:00", "all")
    return copy


def data_of(page: Path) -> dict:
    """Данные, встроенные в страницу, — так, как их увидит браузер: до первого </script>."""
    html = page.read_text("utf-8")
    start = html.index('{"generated"')
    return json.JSONDecoder().raw_decode(html[start:html.index("</script>", start)])[0]


def test_front_pages(site):
    sources = json.loads((site / "sources.json").read_text("utf-8"))["sections"]
    for path, lang in (("index.html", "sr-Latn"), ("ru/index.html", "ru")):
        html = (site / "site" / path).read_text("utf-8")
        assert f'<html lang="{lang}"' in html
        assert not re.search(r"__[A-Z_]{4,}__", html), "в странице осталась непоставленная метка шаблона"
        data = data_of(site / "site" / path)
        assert len(data["sources"]) == sum(len(s["sources"]) for s in sources)
    assert "Большой пожар в Белграде, пожарные на месте 0" in (site / "site/ru/index.html").read_text("utf-8")


def test_foreign_markup_does_not_break_the_page(site, monkeypatch, tmp_path):
    from vestomat import build as b
    monkeypatch.setattr(b, "OUT_DIR", tmp_path)
    data = json.loads((site / "site/data.json").read_text("utf-8"))
    title = "</script><script>alert(1)</script> /*__DATA__*/null __HEAD__"
    data["sources"][0]["items"][0] |= {"title": title, "ru": {"title": title, "summary": title}}
    b.write_pages(data)
    for page in ("index.html", "ru/index.html"):
        html = (tmp_path / page).read_text("utf-8")
        start = html.index('{"generated"')
        around = html[:start] + html[html.index("</script>", start):]  # внутри данных тег безвреден
        assert "<script>alert(1)" not in around
        assert data_of(tmp_path / page)["sources"][0]["items"][0]["title"] == title


def test_private_fields_stay_in_archive(site):
    items = [i for s in json.loads((site / "site/data.json").read_text("utf-8"))["sources"] for i in s["items"]]
    assert not {"what", "entities", "place", "topic", "categories", "author"} & {k for i in items for k in i}
    assert any(a.get("what") for a in json.loads((site / "cache/archive.json").read_text("utf-8")).values())


def test_theme_pages(site):
    themes = json.loads((site / "site/themes.json").read_text("utf-8"))["stories"]
    assert len(themes) == 1 and len(themes[0]["items"]) == 4
    for lang in ("sr", "ru"):
        assert (site / "site" / lang / "plot" / "index.html").exists() and (site / "site" / lang / "arhiv" / "index.html").exists()
        assert len(list((site / "site" / lang / "plot").glob("*/index.html"))) >= 1


def test_service_files(site):
    assert (site / "site/CNAME").exists() == (ROOT / "static/CNAME").exists()
    assert "https://vestomat.rs/ru/" in (site / "site/sitemap.xml").read_text("utf-8")
    assert "</urlset>" in (site / "site/sitemap-themes.xml").read_text("utf-8")
    assert json.loads((site / "site/version.json").read_text("utf-8"))["outlets"] > 50


def test_second_build_survives_dead_feeds(site):
    """Через 15 минут не открылась ни одна лента, кроме последней: новости, переводы и темы — прежние."""
    before = data_of(site / "site/index.html")
    log = build(site, "2026-12-30 10:15:00", "broken")
    after = data_of(site / "site/index.html")
    assert after["generated"] > before["generated"] and "Сюжеты: новых новостей 0" in log
    news = lambda d: {i["url"]: i.get("ru") for s in d["sources"] for i in s["items"]}
    assert news(after) == news(before)
    assert sum(bool(s.get("error")) for s in after["sources"]) > 50
    assert len(json.loads((site / "site/themes.json").read_text("utf-8"))["stories"]) == 1


def themes_of(site):
    return json.loads((site / "cache/stories.json").read_text("utf-8"))


def test_new_rules_wait_for_permission(site):
    """Сменились правила раскладки: без разрешения темы остаются как были (раскладка заново — ≈$6)."""
    before = themes_of(site)
    log = build(site, "2026-12-30 10:30:00", "rules")
    after = themes_of(site)
    assert "раскладываем заново" not in log and after["stories"].keys() == before["stories"].keys()
    log = build(site, "2026-12-30 10:45:00", "rebuild", STORIES_REBUILD="true")
    rebuilt = themes_of(site)
    assert "раскладываем заново: правила изменились" in log and rebuilt["fingerprint"] != before["fingerprint"]
    assert not rebuilt["stories"].keys() & before["stories"].keys()  # номера тем не повторяются
    assert len(rebuilt["items"]) == len(before["items"])


def test_crash_in_themes_keeps_site_and_state(site):
    (site / "commands/stories-commands.json").write_text('{"commands": [{"id": 1, "do": "rename", "story": "s0"}]}')
    state = (site / "cache/stories.json").read_bytes()
    log = build(site, "2026-12-30 16:30:00", "crash", clean=False, STORIES_REBUILD="true")
    assert "Сюжеты: ошибка, состояние не сохранено — RuntimeError: модель не отвечает" in log
    assert (site / "cache/stories.json").read_bytes() == state
    assert (site / "site/ru/plot/index.html").exists() and not (site / "site/plot").exists()
    assert len(data_of(site / "site/index.html")["sources"]) > 50
