"""Дневной бюджет на Claude API — один на всю сборку: перевод, темы, срочное, сводка (с 22.12).

До 22.12 потолок (stories_live.SPEND_DAY, $4) считал только темы: перевод ($0.8–1.4 в день) шёл мимо него, а день
выходил на $2.4–4.2. Пользователь: строгий максимум — $2 в сутки, лучше не больше $1.5.

Сутки — по UTC, как в Anthropic Console: по ней и сверяем. Расход пишется на диск после каждого запроса, а не вместе с
состоянием сюжетов: сборка, упавшая на полпути, деньги уже потратила. Файл — отдельным кэшем Actions (build.yml),
сохраняется и после упавшей сборки.

Лимиты — защита от сбоев, а не способ уложиться в бюджет: в обычный день до них не доходит, дешевле делают сами шаги.
Пользователь, 22.12: «в идеале никогда не должно доходить до этого лимита». Поэтому у каждого шага свой предел, в 2–3 раза
выше его буднего расхода: зациклился один шаг — остановится он, а не остальные. Общий потолок — последний рубеж, а до него в дорогой день
ждёт второстепенное (EXTRAS).
Раскладка заново (stories_live.run) идёт только по ручному разрешению и в бюджет дня не входит.
"""
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

FILE = Path(__file__).parent.parent / "cache" / "budget.json"
STORIES = Path(__file__).parent.parent / "cache" / "stories.json"
DAYS = 60  # сколько дней хранить

# $2 минус запас: запросы, уже ушедшие параллельно, когда счётчик дошёл до порога (≈$0.05), и описания новостей по клику —
# их пишет worker, сборка их расход не видит (не больше ESSENCE_USD_PER_DAY = $0.08)
HARD = 1.90
HARD_ON = {"2026-12-22": 2.00}  # разовый предел дня (UTC): днём 22.12 шло ещё по прежним ценам, пользователь разрешил
# Основное — перевод, темы, срочное, сводка — работает весь день, до HARD: вместе это ≈$1.2–1.4. Дорогой день ужимает
# второстепенное: после EXTRAS_MAX оно ждёт полуночи по UTC, и на сайте это не видно (новости без эпизода, дубль темы до утра).
# До 22.12 вечером было наоборот: после $1.75 шли только перевод и раскладка, и срочное встало в 18:17. Пользователь:
# «мне важно, чтобы основной функционал не переставал работать»
EXTRAS = {"аудит", "эпизоды", "склейка", "итоги"}
EXTRAS_MAX = 1.50
# сводка выходит раз в день, вечером: деньги на неё отложены с утра, остальные шаги их не видят
DIGEST, DIGEST_HOLD = "сводка", 0.08
# предел шага за день; в скобках — ожидаемый будний расход
LIMITS = {
    "перевод": 1.30, "раскладка": 0.90,  # 0.65, 0.33
    "срочное": 0.60, "срочное фильтр": 0.25,  # 0.25, 0.07
    "сводка": 0.30, "аудит": 0.35, "склейка": 0.25, "эпизоды": 0.25,  # 0.07, 0.16, 0.08, 0.10
}
LIMIT = 0.15  # остальные шаги: каждый — до $0.04
_lock = threading.RLock()  # перевод и эпизоды спрашивают модель из нескольких потоков


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def hard() -> float:
    return HARD_ON.get(today(), HARD)


def _load() -> dict:
    try:
        data = json.loads(FILE.read_text("utf-8"))
        # 22.12 файл завёлся с расходом тем за белградские сутки, а они начались в 23:00 UTC: $0.15 вчерашнего дня
        # попали в сегодняшний и остановили срочное и сводку. Верно только то, что записано по шагам
        if day := data["days"].get("2026-12-22"):
            day["usd"] = round(sum(day["steps"].values()), 6)
        return data
    except (OSError, ValueError):
        pass
    # файла нет (первая сборка или кэш пропал): сегодняшний расход тем есть в их состоянии — не начинать день с нуля
    data = {"days": {}, "pending": {}}
    try:
        spent = json.loads(STORIES.read_text("utf-8")).get("spent", {}).get(today(), {})
        if spent.get("usd"):
            data["days"][today()] = {"usd": round(spent["usd"] - spent.get("rebuild", 0), 6), "steps": {}}
    except (OSError, ValueError):
        pass
    return data


def _save(data: dict) -> None:
    data["days"] = dict(sorted(data["days"].items())[-DAYS:])
    FILE.parent.mkdir(exist_ok=True)
    part = FILE.with_suffix(".tmp")
    part.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    part.replace(FILE)


def add(step: str, usd: float, rebuild: bool = False) -> None:
    """Расход запроса. rebuild — раскладка заново по разрешению: видна в файле, но в бюджет дня не идёт."""
    with _lock:
        data = _load()
        day = data["days"].setdefault(today(), {"usd": 0.0, "steps": {}})
        if rebuild:
            day["rebuild"] = round(day.get("rebuild", 0) + usd, 6)
        else:
            day["usd"] = round(day["usd"] + usd, 6)
            day["steps"][step] = round(day["steps"].get(step, 0) + usd, 6)
        _save(data)


def reserve(kind: str, usd: float) -> None:
    """Пакет ушёл к модели, а счёт придёт с ответом, через сборку-другую: до тех пор в расходе дня — оценка.
    usd = 0 — ответ пришёл, пакет отменён или потерян."""
    with _lock:
        data = _load()
        data.setdefault("pending", {}).pop(kind, None)
        if usd:
            data["pending"][kind] = round(usd, 6)
        _save(data)


def total() -> float:
    """Потрачено за сегодня, вместе с оценкой пакетов, которые ещё у модели."""
    with _lock:
        data = _load()
        return data["days"].get(today(), {}).get("usd", 0.0) + sum(data.get("pending", {}).values())


def spent(step: str) -> float:
    return _load()["days"].get(today(), {}).get("steps", {}).get(step, 0.0)


def ceiling(step: str) -> float:
    """До какого расхода за день шагу можно спрашивать модель; пока сводки не было, деньги на неё отложены."""
    if step == DIGEST:
        return hard()
    return (EXTRAS_MAX if step in EXTRAS else hard()) - (0 if spent(DIGEST) else DIGEST_HOLD)


def left(step: str) -> float:
    """Сколько шагу ещё можно сегодня: до его предела и до потолка дня."""
    return min(LIMITS.get(step, LIMIT) - spent(step), ceiling(step) - total())


def allowed(step: str, need: float = 0.0) -> bool:
    """Можно ли шагу спрашивать модель; need — во сколько обойдётся, если известно заранее."""
    return left(step) > need


def report() -> None:
    day = _load()["days"].get(today(), {})
    steps = " · ".join(f"{k} ${v:.2f}" for k, v in sorted(day.get("steps", {}).items(), key=lambda kv: -kv[1]) if v >= 0.005)
    print(f"Бюджет: за {today()} (UTC) ≈ ${total():.3f} из ${hard():.2f}" + (f" ({steps})" if steps else ""), file=sys.stderr)
