"""Запросы к Claude для тем: сразу и пакетами (Message Batches API), расход по шагам и его предохранитель."""
import sys
from datetime import datetime, timedelta

from vestomat import budget, stories, stories_audit, translate
from vestomat.themes.state import by_steps

# склейка, деление больших сюжетов и проверка дня — пакетами (Message Batches API): вдвое дешевле, ответ — обычно
# за минуты, самое позднее за сутки. Пакет отправляет одна сборка, ответы применяет первая сборка после того, как они
# пришли; пока пакет у модели, нового того же вида не шлём. Раскладка заново — сразу: она идёт по сборкам подряд,
# и каждой нужны склейки предыдущей
BATCH_DISCOUNT = 0.5
BATCH_OUT = 3000  # токенов ответа на запрос пакета — для оценки до отправки
BATCH_KINDS = {"merge": "склейка", "lines": "деление", "audit": "проверка дня", "recheck": "перепроверка"}
BATCH_GIVE_UP = timedelta(days=2)  # пакет, который столько не удаётся проверить, забываем: модель держит его сутки


def make_client():
    import anthropic

    return anthropic.Anthropic(max_retries=translate.API_RETRIES)


# промпт → шаг сборки, по которому считается расход; свои промпты модули добавляют сами (STEPS.update)
STEPS = {stories.SYSTEM_PROMPT: "раскладка", stories.RECHECK_PROMPT: "перепроверка", stories.MERGE_PROMPT: "склейка",
         stories.LINES_PROMPT: "деление", stories.CARD_PROMPT: "карточки",
         stories_audit.AUDIT_PROMPT: "аудит", stories_audit.PARTS_PROMPT: "аудит", stories_audit.PLACE_PROMPT: "аудит",
         stories_audit.ADVICE_PROMPT: "аудит", stories_audit.VERIFY_PROMPT: "аудит", stories_audit.DUPS_PROMPT: "аудит"}


def step_of(system: str) -> str:
    """Шаг сборки по системному промпту запроса — для расхода по шагам."""
    return STEPS.get(system, "другое")


# Предохранитель расходов (08.12): 07.12 после выкатки новых эпизодов порог пересборки срабатывал сразу, и эпизоды
# делились бы заново каждую сборку, по $0.13 каждые 15 минут, пока кто-нибудь не заметит. Пределы шагов и дня — в budget.py
# (с 22.12, вместе с переводом): шаг выше своего предела до полуночи по UTC не спрашивает модель, остальные работают.
# Мелкий шаг (SPEND_SMALL) при этом бросает SpendStop: его вызовы обёрнуты, сайт живёт дальше со старыми эпизодами, без
# итогов и т. п. О каждом пределе — одно сообщение в чат бота за день
SPEND_SMALL = {"эпизоды", "итоги", "заголовки sr", "адреса", "имена"}
SPEND_ALERTS: list[str] = []  # сообщения этой сборки — уходят в чат после сохранения состояния (run)


class SpendStop(RuntimeError):
    """Шаг остановлен предохранителем расходов до полуночи."""


def spender(state: dict, day: str):
    """spend(шаг, usage): расход запроса — в state["spent"][день] и по шагам — в state["spent"][день]["steps"].
    spend.allowed(шаг) — можно ли шагу спрашивать модель (предохранитель); spend.rebuilding = True — раскладка заново,
    предохранитель молчит."""
    import threading

    spent = state.setdefault("spent", {})
    told = state.setdefault("spend_alerts", {})
    state["spend_alerts"] = told = {d: v for d, v in told.items() if d >= day} | {day: told.get(day, [])}
    lock = threading.Lock()  # эпизоды спрашивают модель из нескольких потоков (assign_episodes)

    def tell(key: str, text: str) -> None:
        if key not in told[day]:
            told[day].append(key)
            SPEND_ALERTS.append(text)
            print(f"Сюжеты: {text}", file=sys.stderr)

    def allowed(step: str, need: float = 0.0) -> bool:
        if spend.rebuilding or step in spend.finishing:
            return True
        return budget.allowed(step, need)

    def spend(step: str, usage: dict) -> None:
        with lock:
            _spend(step, usage)

    def _spend(step: str, usage: dict) -> None:
        total = spent.setdefault(day, {"calls": 0, "in": 0, "out": 0, "usd": 0.0})
        total["calls"] += 1
        for k in ("in", "out", "usd", "read"):  # read — часть входа из кэша
            total[k] = round(total.get(k, 0) + usage[k], 6)
        name, step = step, total.setdefault("steps", {}).setdefault(step, {"calls": 0, "usd": 0.0})
        step["calls"] += 1
        step["usd"] = round(step["usd"] + usage["usd"], 6)
        budget.add(name, usage["usd"], rebuild=spend.rebuilding)
        if spend.rebuilding:
            return
        if budget.spent(name) >= (limit := budget.LIMITS.get(name, budget.LIMIT)):
            tell(f"{name} {budget.today()}", f"⚠️ Расход: шаг «{name}» за сутки ${budget.spent(name):.2f} — предел ${limit:.2f}, в 2–3 раза "
                                             "выше обычного. Похоже на сбой. Остальные шаги работают.")
        day_budget()

    def day_budget() -> None:
        """Сообщения о бюджете дня (вместе с переводом)."""
        now = budget.total()
        steps = by_steps(spent.get(day, {}))
        if budget.spent("перевод") >= budget.LIMITS["перевод"]:  # перевод идёт до тем и сам сообщить не может
            tell(f"перевод {budget.today()}", f"⚠️ Расход: перевод за сутки ${budget.spent('перевод'):.2f} — вдвое выше обычного. Похоже на сбой. "
                                              "До полуночи по UTC новые новости выходят без перевода, темы работают.")
        if now >= budget.ceiling(""):  # о второстепенном (budget.EXTRAS) не пишем: ждёт до полуночи, делать ничего не надо
            tell(f"потолок {budget.today()}", f"⛔ Расход за сутки ${now:.2f} — потолок ${budget.hard():.2f}. До полуночи по UTC перевод, темы и "
                                              f"срочное ждут. Похоже на сбой. Темы: {steps}")

    def left(step: str) -> float:
        """Сколько шагу ещё можно потратить сегодня: до его предела и до потолка дня."""
        if spend.rebuilding:
            return float("inf")
        return budget.left(step)

    # finishing — шаги, которые доводят начатое до конца: предохранитель их не обрывает (эпизоды заново: оборванная
    # пересборка не сохраняется, и деньги за неё пропали бы зря). Начинают такое, только если влезает в left
    spend.allowed, spend.rebuilding, spend.left, spend.finishing = allowed, False, left, set()
    spend.day_budget, spend.tell = day_budget, tell
    return spend


def ask_with_spending(client, spend):
    """ask для stories.update и stories.merge: запрос к модели сразу, расход — spend."""

    def ask(system: str, content: str, schema: dict, effort: str = stories.EFFORT,
            model: str = stories.MODEL, price: tuple[float, float] | None = None) -> tuple[dict, dict]:
        # останавливаем только мелкие шаги: их вызовы обёрнуты и переживут остановку. Основные шаги внутри раскладки
        # и склейки (перепроверка, фильтр склейки, карточки) спрашивают модель без обёртки — их держит send и потолок дня
        if (step := step_of(system)) in SPEND_SMALL and not spend.allowed(step):
            raise SpendStop(f"шаг «{step}» остановлен предохранителем расходов до полуночи")
        answer, usage = stories.ask_model(client, system, content, schema, effort, model, price)
        spend(step, usage)
        return answer, usage

    ask.allowed, ask.spend = spend.allowed, spend
    return ask


def batch_usd(calls: list[tuple]) -> float:
    """Во сколько обойдётся пакет, примерно: знаки запроса — в токены (кириллица — ≈2.3 знака), ответ — BATCH_OUT токенов."""
    return sum(((len(c[0]) + len(c[1])) / 2.3 * price[0] + BATCH_OUT * price[1]) / 1e6 * BATCH_DISCOUNT
               for c in calls for price in [c[5] or stories.PRICES[c[4]]])


def send(client, state: dict, kind: str, calls: list[tuple], sent: dict, now: str, ask) -> tuple[dict, float] | None:
    """Запросы calls — [(system, content, schema, effort, model, price)] — пакетом вида kind (BATCH_KINDS); sent —
    что понадобится, чтобы применить ответы. Ушли пакетом — None: ответы соберёт collect. Пакет не ушёл или
    спрашивать нечего — ответы сразу: ({номер запроса: ответ}, во что обошлись)."""
    need = batch_usd(calls)
    if calls and not all(getattr(ask, "allowed", lambda *_: True)(step_of(c[0]), need) for c in calls):
        print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не отправлен — предохранитель расходов", file=sys.stderr)
        return None
    if calls:
        try:
            batch = client.messages.batches.create(requests=[{"custom_id": str(k), "params": stories.request(*call[:5])}
                                                             for k, call in enumerate(calls)])
            state.setdefault("batches", {})[kind] = {
                "id": batch.id, "t": now, "steps": [step_of(c[0]) for c in calls],
                "prices": [c[5] or stories.PRICES[c[4]] for c in calls], **sent}
            budget.reserve(kind, need)
            return None
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не ушёл, спрашиваем сразу — {type(exc).__name__}: {exc}"[:300],
                  file=sys.stderr)
    answers, usd = {}, 0.0
    for k, call in enumerate(calls):
        answers[k], usage = ask(*call)
        usd += usage["usd"]
    return answers, usd


def collect(client, state: dict, now: str, spend) -> dict[str, tuple[dict, dict, float]]:
    """Пакеты, на которые модель уже ответила: вид → (что отправили, ответы {номер запроса: ответ}, во что обошлись).
    Расход — со скидкой BATCH_DISCOUNT. Запрос без ответа (ошибка, обрезан) пропадает: его сюжеты попадут в следующий
    пакет того же вида, если всё ещё подходят."""
    done = {}
    for kind, sent in list(state.get("batches", {}).items()):
        try:
            if client.messages.batches.retrieve(sent["id"]).processing_status != "ended":
                continue
            results = list(client.messages.batches.results(sent["id"]))
        except Exception as exc:  # noqa: BLE001
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не проверить — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
            if datetime.fromisoformat(now) - datetime.fromisoformat(sent["t"]) > BATCH_GIVE_UP:
                del state["batches"][kind]
                budget.reserve(kind, 0)
            continue
        budget.reserve(kind, 0)
        answers, usd = {}, 0.0
        for r in results:
            k = int(r.custom_id)
            if r.result.type != "succeeded":
                continue
            try:
                answer, usage = stories.answer_of(r.result.message, sent["prices"][k])
            except (RuntimeError, ValueError) as exc:
                print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}», запрос {k} — {exc}"[:300], file=sys.stderr)
                continue
            usage = {**usage, "usd": usage["usd"] * BATCH_DISCOUNT}
            spend(sent["steps"][k], usage)
            answers[k], usd = answer, usd + usage["usd"]
        if len(answers) < len(results):
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» — без ответа {len(results) - len(answers)} из {len(results)}",
                  file=sys.stderr)
        del state["batches"][kind]
        done[kind] = (sent, answers, usd)
    return done


def cancel(client, state: dict) -> None:
    """Раскладка заново: пакеты, ещё ждущие ответа, — отменить. Их ответы про сюжеты прежней раскладки, применить их
    не к чему, а запросы, до которых модель не дошла, при отмене не оплачиваются."""
    for kind, sent in state.get("batches", {}).items():
        budget.reserve(kind, 0)
        try:
            client.messages.batches.cancel(sent["id"])
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» отменён — раскладываем заново", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 — уже закончился или недоступен: заплачено, ответы просто не нужны
            print(f"Сюжеты: пакет «{BATCH_KINDS[kind]}» не отменить — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
