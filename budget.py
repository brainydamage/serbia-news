"""Дневной бюджет на Claude API — один на всю сборку: перевод, темы, срочное, сводка (с 22.12).

До 22.12 потолок (stories_live.SPEND_DAY, $4) считал только темы: перевод ($0.8–1.4 в день) шёл мимо него, а день
выходил на $2.4–4.2. Пользователь: строгий максимум — $2 в сутки, лучше не больше $1.5.

Сутки — по UTC, как в Anthropic Console: по ней и сверяем. Расход пишется на диск после каждого запроса, а не вместе с
состоянием сюжетов: сборка, упавшая на полпути, деньги уже потратила. Файл — отдельным кэшем Actions (build.yml),
сохраняется и после упавшей сборки.

Чем ближе к потолку, тем меньше шагов остаётся: сначала то, без чего читатель обойдётся, последними — перевод и
раскладка. Раскладка заново (stories_live.run) идёт только по ручному разрешению и в бюджет дня не входит.
"""
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path

FILE = Path(__file__).parent / "cache" / "budget.json"
STORIES = Path(__file__).parent / "cache" / "stories.json"
DAYS = 60  # сколько дней хранить

# $2 минус запас: запросы, уже ушедшие параллельно, когда счётчик дошёл до порога (≈$0.05), и описания новостей по клику —
# их пишет worker, сборка их расход не видит (не больше ESSENCE_USD_PER_DAY = $0.05)
HARD = 1.90
SOFT = 1.50
# до какого расхода за день шаг ещё спрашивает модель. Чего здесь нет — до SOFT
LIMITS = {
    "перевод": HARD, "раскладка": HARD,
    "сводка": 1.85,  # раз в день, вечером, $0.13
    "срочное": 1.75, "срочное фильтр": 1.75, "опровержения": 1.75, "склейка": 1.75, "перепроверка": 1.75,
    "срочное повтор": 1.30, "эпизоды заново": 1.30, "итоги": 1.30,
}
_lock = threading.RLock()  # перевод и эпизоды спрашивают модель из нескольких потоков


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def _load() -> dict:
    try:
        return json.loads(FILE.read_text("utf-8"))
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


def left(step: str) -> float:
    return LIMITS.get(step, SOFT) - total()


def allowed(step: str, need: float = 0.0) -> bool:
    """Можно ли шагу спрашивать модель; need — во сколько обойдётся, если известно заранее."""
    return left(step) > need


def report() -> None:
    day = _load()["days"].get(today(), {})
    steps = " · ".join(f"{k} ${v:.2f}" for k, v in sorted(day.get("steps", {}).items(), key=lambda kv: -kv[1]) if v >= 0.005)
    print(f"Бюджет: за {today()} (UTC) ≈ ${total():.3f} из ${HARD:.2f}" + (f" ({steps})" if steps else ""), file=sys.stderr)
