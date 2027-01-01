"""Новости этой сборки — внешнему получателю: POST {items} на NEWS_HOOK_URL с паролем NEWS_HOOK_TOKEN.

items — новости, впервые увиденные в этой сборке, старые первыми: ссылка, издание, заголовок и подводка с переводом, время и
тема сайта (story), если сюжеты её уже дали: build.py зовёт send после разбора тем. Что из этого нужно, решает получатель.
Адрес или пароль не заданы — шаг пропускается. Ошибка здесь сборку не роняет.
"""

import json
import os
import sys
import traceback
import urllib.request
from pathlib import Path

LIMIT = 500  # после долгого перерыва новых новостей бывает много — берём самые свежие
STORIES = Path(__file__).parent.parent / "cache" / "stories.json"  # состояние сюжетов (themes.state.STATE_FILE)


def story_of() -> dict:
    """url → тема сайта (sNNN). Нет файла или он битый — пусто."""
    try:
        items = json.loads(STORIES.read_text("utf-8")).get("items", {})
    except (OSError, ValueError):
        return {}
    return {url: it["story"] for url, it in items.items() if isinstance(it, dict) and it.get("story")}


def fresh(archive: dict, since: str) -> list[dict]:
    """Новости, у которых seen не раньше since — времени начала сборки (UTC, ISO)."""
    found = [(url, a) for url, a in archive.items() if a.get("seen", "") >= since]
    found.sort(key=lambda x: x[1].get("date") or x[1]["seen"])
    if not found:
        return []
    story = story_of()
    return [{
        "url": url, "source": a.get("source", ""), "title": a.get("title", ""), "summary": a.get("summary", ""),
        "ru": {k: (a.get("ru") or {}).get(k, "") for k in ("title", "summary")},
        "date": a.get("date"), "seen": a["seen"], "story": story.get(url),
    } for url, a in found[-LIMIT:]]


def send(archive: dict, since: str) -> None:
    url, token = os.environ.get("NEWS_HOOK_URL"), os.environ.get("NEWS_HOOK_TOKEN")
    if not (url and token):
        return
    try:
        items = fresh(archive, since)
        if not items:
            return
        request = urllib.request.Request(url, data=json.dumps({"items": items}).encode(), headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json", "User-Agent": "vestomat-build"})
        with urllib.request.urlopen(request, timeout=15) as response:
            print(f"Получателю новостей: {len(items)}, ответ {response.status}", file=sys.stderr)
    except Exception:  # noqa: BLE001 — сайт важнее
        traceback.print_exc()
