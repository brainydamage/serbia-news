"""Состояние тем: загрузка и сохранение, забывание старого, порядок тем страницы и их заголовки, пути к файлам.

Состояние — cache/stories.json, векторы новостей живых сюжетов — cache/story-vectors.npz; оба в кэше GitHub Actions.
"""
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from vestomat import stories

ROOT = Path(__file__).parent.parent.parent
STATE_FILE = ROOT / "cache" / "stories.json"
VECTORS_FILE = ROOT / "cache" / "story-vectors.npz"
# начало новой страницы: 12.11 17:05 по Белграду — с этой сборки у новостей части, история переносов и номера для бота
START = "2026-11-12T16:05:00+00:00"
# новость, опубликованная раньше, чем мы её увидели, на столько, в темы не идёт: это расследования и длинные тексты,
# которые издание отдаёт в RSS с опозданием (BIRN, KRIK, DW). 22.11 DW от 5.11 о делах против СНС попала в тему
# учредительного заседания Скупщины и та на странице «началась 5 ноября». В ленте сайта такие новости остаются
LATE = timedelta(days=3)
# сюжет, который не обновлялся дольше, убираем из состояния вместе с его новостями: архив их уже забыл
# (ARCHIVE_DAYS в build.py — 4 дня), так что заново раскладывать их не придётся
FORGET = timedelta(days=5)
PAGE_WINDOW = timedelta(hours=24)  # на странице — видимые сюжеты, обновлявшиеся за это время (не больше stories.SHOW_TOP)
# порядок сюжетов — по горячести (stories.heat): новый поворот, о котором пишут многие, поднимает сюжет
# заголовок сюжета — из его новостей за столько часов до последней: самая типичная за всё время 13.11 держала
# анонс «пройдут консультации», когда они давно прошли
HEADLINE_RECENT = timedelta(hours=6)
LOCAL_TZ = ZoneInfo("Europe/Belgrade")

NEWS, OUTLETS = ("новость", "новости", "новостей"), ("издание", "издания", "изданий")
SOURCES_FILE = ROOT / "sources.json"

ARHIV_DIR = ROOT / "arhiv"

# основные стороны в порядке спектра: от критичных к SNS через нейтральные. Место в строке — не ранг: порядок один для
# всех сюжетов. Ни «кто больше» (всегда побеждала сторона с большим числом изданий), ни ротация по дням
SR_SPECTRUM = ["independent", "mainstream", "state", "progov"]


def asset(name: str) -> str:
    """Стиль или скрипт страниц тем — файл из themes/assets/."""
    return (Path(__file__).parent / "assets" / name).read_text("utf-8")


def script(name: str) -> str:
    """То же в теге <script>. Метки вроде /*CFG*/ в файле страница заменяет своими данными."""
    return f"<script>\n{asset(name)}</script>"


def load_state() -> tuple[dict, dict]:
    try:
        state = json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return stories.new_state(), {}
    try:
        z = np.load(VECTORS_FILE)
        vectors = dict(zip(json.loads(str(z["urls"])), z["vectors"].astype(np.float32)))
    except (OSError, ValueError, KeyError):
        vectors = {}
    return state, vectors


def save_state(state: dict, vectors: dict) -> None:
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False), "utf-8")
    urls = list(vectors)
    np.savez(VECTORS_FILE, urls=np.array(json.dumps(urls)),
             vectors=np.stack([vectors[u] for u in urls]).astype(np.float16) if urls else np.zeros((0, 0), np.float16))


def known_sources() -> set[str]:
    """Издания из sources.json — по имени, как в новостях."""
    return {src["name"] for s in json.loads(SOURCES_FILE.read_text("utf-8"))["sections"] for src in s.get("sources", [])}


def late(published: str | None, seen: str) -> bool:
    """Опубликована больше чем за LATE до того, как мы её увидели."""
    try:
        return bool(published) and datetime.fromisoformat(seen) - datetime.fromisoformat(published) > LATE
    except (ValueError, TypeError):  # нет даты или она без часового пояса
        return False


def drop_items(state: dict, vectors: dict, gone: list[str]) -> int:
    """Новости — вон из сюжетов и из памяти вместе с векторами, а сюжеты, в которых ничего не осталось, — тоже (имена,
    карточки и прочее за ними подчистит forget_old). Возвращает, сколько убрано."""
    for u in gone:
        it = state["items"].pop(u)
        vectors.pop(u, None)
        story = state["stories"].get(it["story"]) if it["story"] else None
        if story and u in story["urls"]:
            story["urls"].remove(u)
    for sid in [sid for sid, story in state["stories"].items() if not story["urls"]]:
        del state["stories"][sid]
    return len(gone)


def drop_gone_sources(state: dict, vectors: dict, known: set[str]) -> int:
    """Новости изданий, которых больше нет в sources.json, — вон из сюжетов. Иначе убранное издание (18.11 — Google
    News EN и RU, мелкие сайты со всего мира) ещё дни сидело бы в растущих сюжетах и в счёте изданий. Архив помнит их
    ARCHIVE_DAYS — новые новости таких изданий в сюжеты не берём (run)."""
    return drop_items(state, vectors, [u for u, it in state["items"].items() if it["source"] not in known])


def drop_late(state: dict, vectors: dict) -> int:
    """Поздние новости (LATE), разложенные до 22.11, — вон из тем; новые такие в темы не берём (run)."""
    return drop_items(state, vectors, [u for u, it in state["items"].items() if late(it.get("published"), it["seen"])])


def forget_old(state: dict, vectors: dict, now: str) -> None:
    """Убирает давно не обновлявшиеся сюжеты вместе с векторами их новостей."""
    cutoff = (datetime.fromisoformat(now) - FORGET).isoformat()
    for sid in [s for s, story in state["stories"].items() if story["updated"] < cutoff]:
        for u in state["stories"].pop(sid)["urls"]:
            state["items"].pop(u, None)
    # новости без сюжета (до 12.11 так оставались «непонятные», unclear): забываем по времени
    state["items"] = {u: it for u, it in state["items"].items() if it["story"] or it["seen"] >= cutoff}
    if "audited_news" in state:  # отмеченные вечерней проверкой — пока новость помним
        known = {it["n"] for it in state["items"].values()}
        state["audited_news"] = [n for n in state["audited_news"] if n in known]
    state["checked"] = {k: v for k, v in state.get("checked", {}).items()
                        if all(s in state["stories"] for s in k.split("|"))}
    state["checked_names"] = {k: v for k, v in state.get("checked_names", {}).items()
                              if all(s in state["stories"] for s in k.split("|"))}
    state.pop("merged", None)  # кто в кого склеился — только для разбора прогонов; журнал склеек — merges
    # до 13.11 у имени срезалась и закрывающая кавычка названия внутри: «Разрешение на «Югославию»
    state["names"] = {sid: name + "»" * (name.count("«") - name.count("»"))
                      for sid, name in state.get("names", {}).items() if sid in state["stories"]}
    state["named_at"] = {sid: n for sid, n in state.get("named_at", {}).items() if sid in state["stories"]}
    state["named_t"] = {sid: t for sid, t in state.get("named_t", {}).items() if sid in state["stories"]}
    state["pinned"] = {sid: n for sid, n in state.get("pinned", {}).items() if sid in state["stories"]}
    state["episodes"] = {sid: ep for sid, ep in state.get("episodes", {}).items() if sid in state["stories"]}
    state.pop("names_whole", None)  # прежняя разовая чистка обрезанных имён; теперь имена обновляются, когда сюжет вырос
    state["lines"] = {sid: v for sid, v in state.get("lines", {}).items() if sid in state["stories"]}
    state["spun"] = {sid: p for sid, p in state.get("spun", {}).items() if sid in state["stories"]}
    # события, выделенные из одного сюжета до 13.11, склейка могла соединить друг с другом — теперь не соединит
    for a, parent in state["spun"].items():
        for b, other in state["spun"].items():
            if a < b and parent == other and not stories._apart(state, a, b):
                state.setdefault("apart", []).append([sorted(stories._parts(state, a)), sorted(stories._parts(state, b))])
    # журнал склеек и ручные разделения — пока живы их части
    parts = {it["part"] for it in state["items"].values()}
    state["merges"] = [m for m in state.get("merges", []) if parts & set(m["parts"])]
    state["apart"] = [pair for pair in state.get("apart", []) if parts & set(pair[0]) and parts & set(pair[1])]
    # карточка склеенного сюжета живёт, пока жива его часть: unmerge вернёт сюжет с ней
    state["cards"] = {sid: c for sid, c in state.get("cards", {}).items() if sid in state["stories"] or sid in parts}
    state["serbia"] = {sid: c for sid, c in state.get("serbia", {}).items() if sid in state["cards"]}
    state["routine"] = {sid: c for sid, c in state.get("routine", {}).items() if sid in state["cards"]}
    for u in set(vectors) - set(state["items"]):
        del vectors[u]


def is_big(state: dict, sid: str) -> bool:
    return stories.is_big(state, sid)


def by_steps(spent: dict) -> str:
    """Расход дня по шагам, дорогие первыми; пересборка — отдельно (она входит в шаги)."""
    parts = [f"{k} ${v['usd']:.2f}" for k, v in sorted(spent.get("steps", {}).items(), key=lambda kv: -kv[1]["usd"])]
    if spent.get("rebuild"):
        parts.append(f"из них раскладка заново ${spent['rebuild']:.2f}")
    return " · ".join(parts)


def count(n: int, one: str, few: str, many: str) -> str:
    """Число со словом: 1 новость, 3 новости, 5 новостей."""
    word = one if n % 10 == 1 and n % 100 != 11 else few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many
    return f"{n} {word}"


def heat(state: dict, sid: str, now: str) -> float:
    return stories.heat(state, sid, now)


def typical(state: dict, vectors: dict, urls: list[str], fits) -> str | None:
    """Самая типичная из свежих новостей сюжета (HEADLINE_RECENT до последней), подходящих под fits: больше всех
    похожая на остальные такие же. Свежих нет — из всех подходящих; подходящих с вектором нет — None."""
    last = max(datetime.fromisoformat(state["items"][u]["seen"]) for u in urls)
    good = [u for u in urls if u in vectors and fits(u)]
    good = [u for u in good if last - datetime.fromisoformat(state["items"][u]["seen"]) <= HEADLINE_RECENT] or good
    if not good:
        return None
    v = np.stack([vectors[u] for u in good]).astype(np.float32)
    return good[int((v @ v.T).mean(axis=1).argmax())]


def page_stories(state: dict, now: str) -> tuple[list[str], dict[str, float], int]:
    """Сюжеты страницы и их порядок — общие для /sr/plot/, /ru/plot/ и главной: видимые за PAGE_WINDOW, по горячести, SHOW_TOP
    первых. (сюжеты, горячесть, сколько видимых всего)."""
    cutoff = (datetime.fromisoformat(now) - PAGE_WINDOW).isoformat()
    shown = [sid for sid, s in state["stories"].items() if s["updated"] >= cutoff and stories.visible(state, sid)]
    heats = {sid: heat(state, sid, now) for sid in shown}
    shown.sort(key=lambda sid: (heats[sid], state["stories"][sid]["updated"]), reverse=True)
    return shown[:stories.SHOW_TOP], heats, len(shown)


def headline_url(state: dict, vectors: dict, urls: list[str]) -> str:
    """Новость, по которой назван сюжет: самая типичная из свежих с what (typical), без них — первая."""
    return typical(state, vectors, urls, lambda u: bool(state["items"][u].get("what"))) or urls[0]


def headline_of(state: dict, vectors: dict, urls: list[str]) -> str:
    """Заголовок темы — её название (name_stories). Пока названия нет — «что произошло» (what, ровный пересказ без
    кликбейта из перевода) новости headline_url, без what — её заголовок. urls — не вся тема (эпизод, событие) — тоже."""
    sid = state["items"][urls[0]]["story"]
    if len(urls) == len(state["stories"][sid]["urls"]) and (name := state.get("names", {}).get(sid)):
        return name
    it = state["items"][headline_url(state, vectors, urls)]
    return it.get("what") or it["title"]


def _when(state: dict, u: str) -> str:
    return state["items"][u].get("published", state["items"][u]["seen"])


def _unit(v: np.ndarray) -> np.ndarray:
    return v / (np.linalg.norm(v, axis=-1, keepdims=True) + 1e-9)


def typical_of(vectors: dict, urls: list[str], n: int) -> list[str]:
    """n новостей, больше всех похожих на остальные (из не больше 400 — равномерно)."""
    pool = [u for u in urls[::max(len(urls) // 400, 1)] if u in vectors]
    if len(pool) <= n:
        return pool
    v = _unit(np.stack([vectors[u] for u in pool]).astype(np.float32))
    return [pool[i] for i in np.argsort(-(v @ v.mean(axis=0)))[:n]]
