"""IndexNow: говорит Bing и Яндексу, какие страницы сайта новые или обновились (Google протокол не поддерживает).

    python -m vestomat.indexnow before   перед выкладкой: запомнить карту тем, которая сейчас на сайте
    python -m vestomat.indexnow send     после выкладки: отправить темы, которых в ней не было, и главные страницы

О теме сообщаем один раз — когда её адрес впервые появился в карте. Выкладка не удалась — на сайте останется старая карта,
и тема уйдёт со следующей. Ключ публичный по устройству протокола, он лежит в static/<ключ>.txt. Сайт важнее уведомлений:
любая ошибка здесь — строка в логе, а не упавшая сборка."""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone

from vestomat.themes.past_pages import SITEMAP
from vestomat.themes.reader import SITE_URL
from vestomat.themes.state import ROOT

KEY = "d3b6a840f51628e8e129112b16884cfe"
API = "https://api.indexnow.org/indexnow"
LIVE = ROOT / "cache" / "sitemap-live.xml"
MAIN = [f"{SITE_URL}/", f"{SITE_URL}/ru/"]
LIMIT = 10_000  # адресов в одном запросе, предел протокола


def main_due(now: datetime, event: str) -> bool:
    """Главные меняются каждую сборку. Сообщаем при пуше, а в запусках по часам (каждые 15 минут) — раз в 6 часов,
    чтобы не выглядеть спамом."""
    return event == "push" or (now.hour % 6 == 0 and now.minute < 15)


def new_themes() -> list[str]:
    """Темы, которых не было в карте на сайте. Прежней карты нет — ничего: иначе ушли бы все сразу."""
    places = [re.findall(r"<loc>([^<]+)</loc>", p.read_text("utf-8")) if p.exists() else [] for p in (LIVE, SITEMAP)]
    was, now = places
    return [u for u in now if u not in set(was)] if was else []


def before() -> None:
    LIVE.unlink(missing_ok=True)
    request = urllib.request.Request(f"{SITE_URL}/{SITEMAP.name}", headers={"User-Agent": "vestomat-build"})
    with urllib.request.urlopen(request, timeout=20) as r:
        LIVE.write_bytes(r.read())


def send(now: datetime, event: str) -> None:
    themes = new_themes()
    urls = ((MAIN if main_due(now, event) else []) + themes)[:LIMIT]
    if not urls:
        print("IndexNow: новых тем нет")
        return
    body = {"host": SITE_URL.removeprefix("https://"), "key": KEY, "keyLocation": f"{SITE_URL}/{KEY}.txt", "urlList": urls}
    request = urllib.request.Request(API, json.dumps(body).encode(), {"Content-Type": "application/json; charset=utf-8"})
    with urllib.request.urlopen(request, timeout=20) as r:
        print(f"IndexNow: HTTP {r.status}, адресов тем {len(themes)}, всего {len(urls)}")


if __name__ == "__main__":
    try:
        if sys.argv[1] == "before":
            before()
        else:
            send(datetime.now(timezone.utc), os.environ.get("GITHUB_EVENT_NAME", ""))
    except (OSError, ValueError) as ex:
        print(f"IndexNow: не вышло — {ex}", file=sys.stderr)
