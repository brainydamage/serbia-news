"""Эпизоды больших тем: модель выделяет их по заголовкам и относит к ним новости."""
import json
import sys
from datetime import datetime, timedelta, timezone

from vestomat import stories
from vestomat.themes.model import STEPS, SpendStop
from vestomat.themes.state import _when

# большая тема на странице — по эпизодам: 22.11 s9278 (учредительное заседание Скупщины, 2000 новостей за неделю)
# сплошной лентой по дням читать было невозможно. На странице — самые горячие эпизоды сверху, как темы.
# До 08.12 эпизоды были группами похожих новостей (k-means по векторам), модель только называла готовые группы. Похожесть
# ловит слова, а не события: в теме выборов (2500 новостей, 9 групп) всё со словами «РИК», «кандидатура», «подписи»
# смешивалось — Вулин, не сумевший выдвинуться, шёл в «Кандидатуру Зораны Михайлович», а регистрация Карича — свежий
# поворот без своей группы — расползалась по «Подаче подписей» и «Срокам работы РИК»: новости после сборки групп шли в
# ближайшую по вектору. Теперь эпизоды делает модель по заголовкам: EPISODE_PROMPT по выборке выделяет эпизоды с
# определением (about), EPISODE_ASSIGN_PROMPT относит к ним все новости пачками, а новые — каждую сборку. Новость не о
# каком эпизоде («new») — в «Другое»; набралось таких EPISODE_NEW — эпизоды заново, как и при росте темы в EPISODES_REDO раза
EPISODES_FROM = 300  # со скольких новостей тема показывается по эпизодам (22.11: со 100 делились и темы, которые лентой читаются и так)
EPISODES_REDO = 1.25
EPISODE_PLAN = 80  # сколько заголовков за всё время темы видит модель, выделяя эпизоды (равномерно по времени)
EPISODE_PLAN_RECENT, EPISODE_RECENT = 40, timedelta(hours=48)  # и ещё столько — за последние 48 часов: новые повороты
EPISODE_CHUNK = 150  # сколько новостей относить к эпизодам за запрос
EPISODE_WORKERS = 6  # запросов одновременно при сборке эпизодов заново
# 21.12 тема Барича (10 тыс. новостей) делилась заново два раза за сутки, по 66 запросов — $0.6 из $2.8 дня. Поэтому тема
# от EPISODES_WHOLE новостей заново не делится: новости «ни к одному» дают новые эпизоды к прежним (more_episodes, 2–4 запроса)
EPISODES_WHOLE = 1500
EPISODES_MAX = 18  # с добавленными
EPISODE_NEW = (15, 0.03)  # эпизоды заново, когда «ни к одному» набралось столько новостей или такая доля темы
EPISODE_EFFORT = "medium"
# сколько стоит один запрос эпизодов — для прикидки пересборки (21.12: 65 запросов пересборки Барича — $0.285, по $0.0044;
# с запасом). Не влезает пересборка в остаток дня — откладываем, а новые новости относим к прежним эпизодам
EPISODE_CALL_USD = 0.005
EPISODE_OTHER = {"ru": "Другое", "sr": "Ostalo"}
EPISODE_PROMPT = """Ты делишь большую тему агрегатора новостей о Сербии на эпизоды для читателя.
Вход — JSON: theme — название темы; count — сколько в ней новостей; news — выборка её заголовков и пересказов по-русски с датами, по порядку времени: часть — равномерно за всё время темы, часть — за последние два дня.
Выдели от 4 до 12 эпизодов — отдельных событий или линий внутри темы, которые читатель захочет читать по отдельности. Эпизод — одно событие или цепочка шагов одного участника (выдвижение, сбор подписей и регистрация одного кандидата; решения одного органа по одному вопросу), а не тип новостей и не набор слов. Эпизоды не пересекаются: любая новость темы должна подходить ровно к одному. Заметное событие — свой эпизод, даже если оно свежее и новостей о нём пока мало; мелочи одного рода — вместе.
Для каждого верни id (E0, E1, …), ru — название по-русски, sr — то же по-сербски латиницей, about — одной фразой по-русски, какие новости сюда относятся (и, если есть похожий эпизод, — чем они отличаются): общим описанием, а не перечнем уже известных случаев — к эпизоду должны подойти и новые новости того же рода (не «снятие кандидатур Шаровича и Антониевича», а «кандидаты, которые сняли кандидатуру или не смогли выдвинуться»).
Название — от двух до шести слов, как подзаголовок раздела: именительный падеж, без глагола в личной форме, без оценок, без кавычек вокруг и без точки в конце («Выбор председателя Скупщины», «Нападение на Лидию Вукичевич», «Выдвижение Ивицы Дачича»). Не повторяй название темы. Имена людей и организаций по-сербски — в сербском написании (Vukićević, Čupić, SNS)."""
EPISODE_MORE_PROMPT = """Большая тема агрегатора новостей о Сербии уже разделена на эпизоды. Накопились новости, которые ни к одному не подошли, — выдели среди них новые эпизоды.
Вход — JSON: theme — название темы; episodes — нынешние эпизоды: ru — название, about — какие новости к нему относятся; news — новости, не подошедшие ни к одному, с датами.
Верни от 0 до 4 новых эпизодов — отдельных событий или линий, о которых в news несколько новостей. Новый эпизод не пересекается с нынешними. Разрозненные мелочи в эпизод не собирай: нет заметных событий — верни пустой список.
Для каждого верни id (E0, E1, …), ru — название по-русски, sr — то же по-сербски латиницей, about — одной фразой по-русски, какие новости сюда относятся.
Название — от двух до шести слов, как подзаголовок раздела: именительный падеж, без глагола в личной форме, без оценок, без кавычек вокруг и без точки в конце. Не повторяй название темы. Имена людей и организаций по-сербски — в сербском написании (Vukićević, Čupić, SNS)."""
EPISODE_SCHEMA = {
    "type": "object",
    "properties": {
        "episodes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "ru": {"type": "string"}, "sr": {"type": "string"},
                               "about": {"type": "string"}},
                "required": ["id", "ru", "sr", "about"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["episodes"],
    "additionalProperties": False,
}
EPISODE_ASSIGN_PROMPT = """Ты относишь новости большой темы агрегатора новостей о Сербии к её эпизодам.
Вход — JSON: theme — название темы; episodes — эпизоды: id, ru — название, about — какие новости к нему относятся; news — новости: id, date, text — заголовок и пересказ по-русски.
Для каждой новости верни id и e — id эпизода, о котором она. Новость о нескольких эпизодах — к тому, о котором она прежде всего (о чём заголовок). Новый случай того же рода, что эпизод (другой кандидат, который не смог выдвинуться, — к эпизоду об отказах), — к этому эпизоду. Если новость не подходит ни к одному эпизоду — она о другом событии, которого среди эпизодов нет, — e равно "new". Верни ответ для каждой новости из news."""
EPISODE_ASSIGN_SCHEMA = {
    "type": "object",
    "properties": {
        "a": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "e": {"type": "string"}},
                "required": ["id", "e"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["a"],
    "additionalProperties": False,
}


def _episode_line(state: dict, u: str) -> str:
    return f"{_when(state, u)[:10]} {stories.text_of(state['items'][u])}"


def plan_episodes(state: dict, sid: str, ask) -> list[dict]:
    """Эпизоды темы от модели (EPISODE_PROMPT) по выборке заголовков: [{"id", "ru", "sr", "about"}]."""
    urls = sorted(state["stories"][sid]["urls"], key=lambda u: _when(state, u))
    last = datetime.fromisoformat(_when(state, urls[-1]))
    recent = [u for u in urls if last - datetime.fromisoformat(_when(state, u)) <= EPISODE_RECENT]
    picked = urls[::max(len(urls) // EPISODE_PLAN, 1)] + recent[::max(len(recent) // EPISODE_PLAN_RECENT, 1)]
    picked = sorted(set(picked), key=lambda u: _when(state, u))
    content = json.dumps({"theme": state.get("names", {}).get(sid, ""), "count": len(urls),
                          "news": list(dict.fromkeys(_episode_line(state, u) for u in picked))}, ensure_ascii=False)
    answer, _ = ask(EPISODE_PROMPT, content, EPISODE_SCHEMA, EPISODE_EFFORT)
    eps = _episodes_of(answer)
    if len(eps) < 2:
        raise ValueError(f"эпизодов {len(eps)}")
    return eps


def _episodes_of(answer: dict) -> list[dict]:
    eps, seen = [], set()
    for x in answer["episodes"]:
        ru = stories.clean_name(x.get("ru", ""))
        if ru and x["id"] not in seen:
            seen.add(x["id"])
            eps.append({"id": x["id"], "ru": ru, "sr": stories.clean_name(x.get("sr", "")) or ru,
                        "about": " ".join(x.get("about", "").split())})
    return eps


def more_episodes(state: dict, sid: str, stored: dict, ask) -> int:
    """Новые эпизоды большой темы из новостей «ни к одному» (EPISODE_MORE_PROMPT) — к прежним, те не трогаем. Меняет stored;
    возвращает, сколько добавлено."""
    none = set(stored["none"])
    urls = sorted((u for u in state["stories"][sid]["urls"] if state["items"][u]["n"] in none), key=lambda u: _when(state, u))
    picked = urls[::max(len(urls) // (EPISODE_PLAN + EPISODE_PLAN_RECENT), 1)]
    content = json.dumps({"theme": state.get("names", {}).get(sid, ""),
                          "episodes": [{"ru": ep["ru"], "about": ep["about"]} for ep in stored["eps"]],
                          "news": list(dict.fromkeys(_episode_line(state, u) for u in picked))}, ensure_ascii=False)
    answer, _ = ask(EPISODE_MORE_PROMPT, content, EPISODE_SCHEMA, EPISODE_EFFORT)
    first = max((int(ep["id"][1:]) for ep in stored["eps"] if ep["id"][1:].isdigit()), default=-1) + 1
    room = max(EPISODES_MAX - len(stored["eps"]), 0)
    new = [{**ep, "id": f"E{first + k}"} for k, ep in enumerate(_episodes_of(answer)[:room])]
    if new:
        got = assign_episodes(state, sid, new, urls, ask, EPISODE_WORKERS)
        new = [{**ep, "ns": ns} for ep in new if (ns := sorted(n for n, e in got.items() if e == ep["id"]))]
        stored["eps"] = stored["eps"] + new
        none -= {n for ep in new for n in ep["ns"]}
    stored["none"] = sorted(none)
    stored["none_at"] = len(none)
    return len(new)


def assign_episodes(state: dict, sid: str, eps: list[dict], urls: list[str], ask, workers: int = 1) -> dict[int, str]:
    """К какому эпизоду каждая новость (EPISODE_ASSIGN_PROMPT): {номер новости: id эпизода или "new"}. Пачками по
    EPISODE_CHUNK, до workers запросов сразу. Пачка без ответа — её новостей нет в итоге (отнесём в следующей сборке)."""
    from concurrent.futures import ThreadPoolExecutor

    ids = {ep["id"] for ep in eps}
    known = {state["items"][u]["n"] for u in urls}
    episodes_ = [{"id": ep["id"], "ru": ep["ru"], "about": ep["about"]} for ep in eps]

    def one(chunk: list[str]) -> dict[int, str]:
        content = json.dumps({"theme": state.get("names", {}).get(sid, ""), "episodes": episodes_, "news": [
            {"id": f"N{state['items'][u]['n']}", "date": _when(state, u)[:10], "text": stories.text_of(state["items"][u])}
            for u in chunk]}, ensure_ascii=False)
        try:
            answer, _ = ask(EPISODE_ASSIGN_PROMPT, content, EPISODE_ASSIGN_SCHEMA, EPISODE_EFFORT)
        except SpendStop:  # не сохранять эпизоды без новостей: остаются прежние
            raise
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: эпизоды {sid} — пачка не отнесена: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            return {}
        out = {}
        for x in answer["a"]:
            n = x["id"][1:]
            if n.isdigit() and int(n) in known:
                out[int(n)] = x["e"] if x["e"] in ids else "new"
        return out

    chunks = [urls[k:k + EPISODE_CHUNK] for k in range(0, len(urls), EPISODE_CHUNK)]
    got = {}
    with ThreadPoolExecutor(max(1, min(workers, len(chunks)))) as pool:
        for part in pool.map(one, chunks):
            got.update(part)
    return got


def name_episodes(state: dict, vectors: dict, ask, sids: list[str]) -> int:
    """Эпизоды больших тем страницы (EPISODES_FROM). Заново (plan_episodes и все новости — assign_episodes) — если
    эпизодов ещё нет, они старого вида (k-means до 08.12), тема выросла в EPISODES_REDO раза или новостей «ни к
    одному» набралось EPISODE_NEW; иначе к эпизодам относятся только новые новости. Возвращает, сколько тем делили заново."""
    store = state.setdefault("episodes", {})
    redone = 0
    for sid in sids:
        urls = state["stories"][sid]["urls"]
        if len(urls) < EPISODES_FROM:
            continue
        stored = store.get(sid)
        none = set(stored.get("none", [])) if stored else set()
        # «ни к одному» считаем только с прошлой сборки эпизодов: сразу после неё их бывает 4% (104 в теме выборов),
        # и порог заставлял бы делить заново каждую сборку
        fresh = not stored or "about" not in stored["eps"][0]
        whole = len(urls) < EPISODES_WHOLE
        if (fresh or whole and len(urls) >= stored["size"] * EPISODES_REDO
                or len(none) - stored.get("none_at", len(none)) >= max(EPISODE_NEW[0], EPISODE_NEW[1] * len(urls))):
            # пересборка — разовый расход на весь размер темы: начинаем, только если она влезает в остаток дня,
            # и тогда доводим до конца, предохранитель её не обрывает (spend.finishing)
            cost = (-(-(len(urls) if fresh or whole else len(none)) // EPISODE_CHUNK) + 1) * EPISODE_CALL_USD
            spend = getattr(ask, "spend", None)
            room = spend.left("эпизоды") if spend else float("inf")
            if cost <= room and not (fresh or whole):
                added = more_episodes(state, sid, stored, ask)
                print(f"Сюжеты: эпизоды {sid} — новых к прежним: {added}", file=sys.stderr)
                none = set(stored["none"])
            elif cost <= room:
                if spend:
                    spend.finishing.add("эпизоды")
                try:
                    eps = plan_episodes(state, sid, ask)
                    got = assign_episodes(state, sid, eps, urls, ask, EPISODE_WORKERS)
                finally:
                    if spend:
                        spend.finishing.discard("эпизоды")
                store[sid] = {"size": len(urls), "eps": [{**ep, "ns": sorted(n for n, e in got.items() if e == ep["id"])} for ep in eps],
                              "none": sorted(n for n, e in got.items() if e == "new")}
                store[sid]["none_at"] = len(store[sid]["none"])
                redone += 1
                continue
            else:
                print(f"Сюжеты: эпизоды {sid} заново отложены — ≈${cost:.2f}, а до порога осталось ${max(room, 0):.2f}", file=sys.stderr)
            if fresh:  # относить новые новости не к чему
                continue
        placed = {n for ep in stored["eps"] for n in ep["ns"]} | none
        late = [u for u in urls if state["items"][u]["n"] not in placed][-EPISODE_CHUNK:]
        if not late:
            continue
        got = assign_episodes(state, sid, stored["eps"], late, ask)
        for ep in stored["eps"]:
            ep["ns"] = sorted(set(ep["ns"]) | {n for n, e in got.items() if e == ep["id"]})
        stored["none"] = sorted(none | {n for n, e in got.items() if e == "new"})
    return redone


def episodes(state: dict, vectors: dict, sid: str) -> list[tuple[dict, list[str]]]:
    """Эпизоды темы для страницы: [(эпизод с ru и sr, его новости)], самые горячие сверху — как темы на главной
    (stories.heat): каждое издание даёт очко за свою последнюю новость в эпизоде, очко вдвое тает за 12 часов. Так
    наверху то, о чём много изданий пишут сейчас, а одна запоздалая новость старый эпизод не поднимает. Новости ни
    к одному эпизоду (и ещё не отнесённые) — «Другое», последним. Эпизодов нет — []."""
    stored = state.get("episodes", {}).get(sid)
    urls = state["stories"][sid]["urls"]
    if not stored or len(urls) < EPISODES_FROM:
        return []
    of = {n: k for k, ep in enumerate(stored["eps"]) for n in ep["ns"]}
    members = [[] for _ in stored["eps"]]
    other = []
    for u in urls:
        k = of.get(state["items"][u]["n"])
        (members[k] if k is not None else other).append(u)
    out = [(ep, sorted(m, key=lambda u: _when(state, u))) for ep, m in zip(stored["eps"], members) if m]
    now = datetime.fromisoformat(state.get("built") or datetime.now(timezone.utc).isoformat())

    def hotness(members: list[str]) -> float:
        latest = {}
        for u in members:
            latest[state["items"][u]["source"]] = max(latest.get(state["items"][u]["source"], ""), _when(state, u))
        return sum(0.5 ** ((now - datetime.fromisoformat(t)) / stories.HEAT_HALF_LIFE) for t in latest.values())
    out.sort(key=lambda em: (hotness(em[1]), _when(state, em[1][-1])), reverse=True)
    if other:
        out.append((EPISODE_OTHER, sorted(other, key=lambda u: _when(state, u))))
    return out


STEPS.update({EPISODE_PROMPT: "эпизоды", EPISODE_MORE_PROMPT: "эпизоды", EPISODE_ASSIGN_PROMPT: "эпизоды"})
