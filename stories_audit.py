"""Проверка тем из топа — раз в день (AUDIT_HOURS по Белграду), в первой сборке после этого часа.

Топ — stories.SHOW_TOP тем с самой высокой за день горячестью среди тех, что хоть раз были на странице
(stories.hot); их горячесть отмечает каждая сборка (note_top). Модель (AUDIT_MODEL) читает новости, пришедшие в тему
с прошлой проверки (state["audit_seen"] — когда тему проверили), и отмечает те, что совсем не про её ситуацию.
Большие темы (PARTS_MIN_NEWS) она ещё и разбирает по составу: какие влитые в них части про другую ситуацию.
С 08.12 каждую находку перепроверяет отдельный запрос (verify: повод новости и его связь с темой), в отчёт идут только
подтверждённые; где новости на месте, а название темы их не покрывает, — предложение названия (кнопка «Назвать»).
С 22.11 проверка сама исправляет: каждую находку Haiku сначала относит к подходящей теме (place) или в свою, и уверенные,
с которыми Haiku согласен, применяются сразу (_fix); кнопка «Вернуть» в отчёте отменяет исправление (_undo).
Отчёт — в Telegram через приёмник жалоб (path="stories", как итоги команд): доля ошибок, откуда они пришли
(раскладка, склейка, перепроверка…), что исправлено, кнопки для остального; ничего не нашлось — отчёта нет. Раз в
неделю — сводка без кнопок: сколько прочитано и чужого, что исправлено, откуда ошибки, и закономерности по ошибкам недели
(state["audit_errors"]). Итоги проверки — в state["audits"][день T час]; находки — в state["audit_found"][день],
с номерами подряд за день: кнопка отчёта («fix:день:находка», worker) знает только день. Уже отмеченные новости — в state["audited_news"].
До 18.11 проверка была раз в сутки и читала каждый изменившийся сюжет целиком (Opus, $0.3–0.65 за вечер).
"""
import json
from collections import Counter
from datetime import datetime, timedelta

import stories

AUDIT_HOURS = (17,)  # по Белграду, до вечерней сводки; до 22.12 — (11, 17, 23), $0.4–0.55 в день
# в теме от AUDIT_TRUST новостей не перечитываем то, что положила раскладка: 14–21.12 из 12,4 тыс. таких новостей чужими
# были 122 (1%), а из 938 пришедших склейкой — 408. Половина новостей проверки — раскладка в Бариче и выборах
AUDIT_TRUST = 1000
AUDIT_MODEL, AUDIT_EFFORT = stories.SONNET, "medium"
AUDIT_PRICE = stories.PRICES[stories.SONNET]  # вход / выход за 1M токенов, $
AUDIT_KNOWN = 5  # сколько уже проверенных новостей темы модель видит для понимания, о чём она
AUDIT_BATCH = 200  # новостей в одном запросе: большой сюжет — один, мелкие — пачкой
AUDIT_DAYS = 14  # сколько дней итогов хранить — для сравнения с прошлой проверкой
MESSAGE = 1000  # приёмник жалоб режет сообщение до 1000 знаков
MESSAGES = 20  # и берёт не больше 20 за раз: отчёт длиннее уходит несколькими порциями
REPORT_MAX = 40  # больше сообщений за одну проверку не шлём
PLOT_URL = "https://vestomat.rs/plot/"  # страница темы (stories_live), #n<номер> — новость на ней
ADVICE_AT = (6, "17")  # советы по правилам — раз в неделю: воскресенье (weekday), проверка в 17 — по ошибкам за 7 дней
ADVICE_PER_FINDING = 5  # сколько новостей находки идёт в советы

# 24.11 проверка была строже правил: 47 «чужих» (8.7%), из них 13 — перепалка Вучича и Фриц на том же заседании.
# Большую тему она видела по карточке первого эпизода (s13840 — «консультации по формированию комитетов»), и любой другой
# эпизод заседания казался чужим. Теперь у большой темы — название и вся тема (theme_view), в промпте — что на месте и что
# чужое, на примерах того дня
AUDIT_PROMPT = f"""Ты проверяешь темы агрегатора новостей о Сербии перед показом читателям. {stories.RULES}

Вход — JSON: stories — темы, id вида S…: name — название темы, event — её ситуация (если определена), whole — у большой темы: самые типичные её новости за всё время; ситуация большой темы — вся тема по name и whole, а не её первый эпизод; known — несколько её последних новостей, проверенных раньше; news — новые новости темы, их и проверяешь: n — номер, t — время UTC, source — издание, what — что произошло.
Для каждой темы верни findings — новые новости, которым в ней не место: они про другую ситуацию, а общие с темой только участник, ведомство, город или область. Эпизоды, развитие, последствия, реакции и споры той же ситуации — на месте, даже если это отдельное событие.
Сверяй новость с ситуацией всей темы, а не с одним её эпизодом. Всё, что сказано или случилось на том же заседании, съезде или процессе, — его эпизод, о чём бы ни говорили: выступления на любой предмет, перепалки, инциденты в зале и на галерее, мелочи о самих участниках; пресс-конференции и заявления участников о нём — реакция. Так, в теме учредительного заседания Скупщины на месте перепалка Вучича и Фриц в зале о навесе в Нови-Саде, перевязанный палец Вучича на заседании и пресс-конференция депутатов после него. Чужое — другое дело или событие, с которым тему связывают только общие люди, ведомство или слова: в теме «Задержания по делу фонда ПИО в Бачкой Паланке» — задержание Павле Бихали по делу о деньгах на избирательную кампанию.
У находки: kind — foreign; news — номера n (новости про одну и ту же чужую ситуацию — в одной находке); why — одной фразой, почему им здесь не место; sure — true, если повод новости явно другой (другое дело, событие или процесс) и с темой её связывают только участник, место или фон; false — если она может оказаться эпизодом, развитием или реакцией на ситуацию темы. Уверенные находки исправляются сами, без редактора. Всё на месте — пустой findings."""

# Разбор состава больших тем: тема собирается из частей (сюжетов, влитых склейкой), и проверка новых новостей не видит
# того, что влилось раньше. 22.11 в s9278 (заседание Скупщины, 1999 новостей, 73 части) лежали переговоры о составе
# правительства (s11927, s9723, s10816…) — при отдельной теме s10967 «Формирование правительства» —, годовой доклад
# Еврокомиссии и уборка граффити Чупичем. Модель видит каждую часть строкой: сколько новостей, когда, первая и последняя
PARTS_MIN_NEWS = 60  # тема с таким числом новостей — большая
PARTS_MIN = 3  # и хотя бы с таким числом частей
PARTS_SHOWN = 150  # частей в запросе — самые большие
AUTO_SHARE = 0.4  # сама выносит не больше этой доли новостей темы: больше — пусть посмотрит редактор

PARTS_PROMPT = f"""Ты проверяешь состав больших тем агрегатора новостей о Сербии. {stories.RULES}

Тема собрана из частей: часть — сюжет, который раскладка завела отдельно, а потом склейка или раскладка влила в тему. Разрастаясь, тема могла вобрать части про другую ситуацию — с теми же участниками, местом или фоном.
Вход — JSON: name — название темы, event — её ситуация (если определена), whole — у большой темы: самые типичные её новости за всё время; ситуация большой темы — вся тема по name и whole, а не её первый эпизод; parts — части, id вида P…: news — сколько в ней новостей, from и to — даты первой и последней новости, what — что произошло в первой и в последней новости части; у ядра темы core — true, его не трогаешь.
Верни findings — части про другую ситуацию: другое дело, событие или процесс. Например, переговоры о составе правительства — другой процесс, чем учредительное заседание парламента; а выступление на том же заседании о другом — эпизод заседания, на месте. Части про одну и ту же чужую ситуацию — в одной находке. Эпизоды, развитие, последствия, реакции и споры ситуации темы — на месте.
У находки: parts — id частей; why — одной фразой, почему им здесь не место; sure — true, если ситуация явно другая и с темой её связывают только участники, место или фон; false — если это может быть эпизодом или развитием ситуации темы. Уверенные находки исправляются сами. Всё на месте — пустой findings."""

PARTS_SCHEMA = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"parts": {"type": "array", "items": {"type": "string"}},
                               "why": {"type": "string"}, "sure": {"type": "boolean"}},
                "required": ["parts", "why", "sure"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["findings"],
    "additionalProperties": False,
}

# Куда переносить чужое: в тему, к ситуации которой оно относится, а не всегда в новую — 22.11 выплаты вкладчикам
# «Алта банки» лежали в теме «Поштанской штедионицы», а переговоры о правительстве — в теме заседания Скупщины, хотя
# у обеих ситуаций были свои темы. Решает Haiku по темам, похожим по словам; тема, где новости лежат сейчас, — среди
# кандидатов: выберет её — находку сама не исправляем (две модели разошлись)
PLACE_PROMPT = f"""Ты переносишь новости между темами агрегатора новостей о Сербии. {stories.RULES}

Проверка сочла группы новостей чужими в их теме. Вход — JSON: groups — группы, id вида G…: from — тема, где они сейчас, news — что произошло (несколько новостей группы), candidates — id тем, похожих по словам (from среди них); stories — эти темы, id вида S…: name — название, event — ситуация (если определена), whole — у большой темы: самые типичные её новости за всё время; ситуация большой темы — вся тема по name и whole, а не её первый эпизод; news — несколько её новостей (у темы from — без новостей самих групп).
Для каждой группы: event — повод её новостей одной фразой; target — тема из её candidates, к ситуации которой они относятся (та же ситуация, её эпизод, развитие, последствие или реакция именно на неё), или пустая строка, если ни к одной — тогда у них будет своя тема. Если группа всё-таки про ситуацию темы from — target равен from. Общий участник, ведомство, место или область — ещё не повод выбрать тему."""

PLACE_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "event": {"type": "string"}, "target": {"type": "string"}},
                "required": ["id", "event", "target"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["groups"],
    "additionalProperties": False,
}
PLACE_CANDIDATES = 5  # тем-кандидатов на группу, кроме своей
PLACE_WINDOW_H = 72  # кандидаты — темы, обновлявшиеся за столько часов
PLACE_SHOWN = 5  # сколько новостей группы видит модель
PLACE_BATCH = 15  # групп в одном запросе

# Перепроверка находок (08.12): проверка ищет чужое сразу в сотнях новостей, решает «чужая» раньше, чем пишет почему,
# и видит новость одной строкой. В отчёте 08.12, 17:00 из 17 находок дельных было 3–4: фильм «Затворник» о Вучичевиче —
# «не развитие дела», Вулин отказался баллотироваться — «относится к выборам, но не повод», пиджак Чупича —
# «эпизод сессии», и всё равно чужие. Теперь каждую находку перепроверяет отдельный запрос, как перепроверка раскладки:
# сначала повод новости, потом связь с ситуацией темы (LINKS); у новости — заголовок и самая похожая новость темы (по ней
# видно, к чему новость примыкает). Чужой находку признаём, только если большинство её новостей уходит (не KEEP_LINKS).
# Отклонённые в отчёт не идут, а если их новости на месте, но название темы уже её (s21607 «Встречи Чупича с послами
# Катара, США и Израиля» и встреча с послом Украины), — предложение названия
VERIFY_PROMPT = f"""Ты перепроверяешь находки проверки тем агрегатора новостей о Сербии. {stories.RULES}

Проверка сочла группы новостей чужими в их темах. Она часто ошибается: принимает эпизод, развитие или реакцию за другую ситуацию, судит по одному слову новости или по узкому названию темы, а не по самой теме.
Вход — JSON: stories — темы, id вида S…: name — название, event — ситуация (если определена), whole — у большой темы: самые типичные её новости за всё время, её ситуация — вся тема по name и whole, а не первый эпизод; news — несколько других её новостей; groups — находки, id вида G…: story — тема, где лежат новости; claim — почему проверка сочла их чужими; news — новости, id вида N…: title — заголовок, what — что произошло, near — самая похожая на неё другая новость той же темы.
Для каждой новости сначала event — её повод одной фразой по самой новости: кто что сделал или что произошло. Потом link — как этот повод связан с ситуацией темы (по name, event, whole и её новостям, а не по одному названию; claim — только подсказка, где искать, сверяй сам):
{stories.LINKS}
Для каждой группы ещё name: если её новости на месте (same, development, consequence, reaction), а название темы их не покрывает — называет один этап, лишь часть её случаев или устарело, хотя по своим новостям тема шире, — название, которое покрывает всю тему, по-русски, в стиле её названия, до 80 знаков; иначе пустая строка."""

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "news": {"type": "array", "items": {
                        "type": "object",
                        "properties": {"id": {"type": "string"}, "event": {"type": "string"},
                                       "link": {"type": "string", "enum": list(stories.LINK_ENUM)}},
                        "required": ["id", "event", "link"],
                        "additionalProperties": False}},
                    "name": {"type": "string"},
                },
                "required": ["id", "news", "name"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["groups"],
    "additionalProperties": False,
}
VERIFY_SHOWN = 4  # сколько новостей находки перепроверяем — большая находка (часть темы) выборкой по времени
VERIFY_BATCH = 10  # находок в одном запросе
NAME_MAX = 80

# Дубли в топе (09.12): склейка сравнивает темы попарно и только похожие по словам (MERGE_SIM), а раскладка открывает
# новую тему, если прежняя не нашлась среди похожих. Тема, связанная с другой причиной, а не словами, так и остаётся
# отдельной: 08.12 «Взлом электронного дневника» (прокуратура по заявлению Tesla Software) открылась без кандидатов рядом
# с «Сбоем esDnevnik», а склейка сочла их разными — по типичным новостям сбоя («не работает») взлом не виден.
# Теперь Sonnet видит весь топ разом, у каждой темы — новости от первой до последней, и называет пары об одной
# ситуации. Склеиваем сами (кнопка «Вернуть» — unmerge); если обе темы большие — только предлагаем
DUPS_PROMPT = f"""Ты ищешь дубли среди тем главной страницы агрегатора новостей о Сербии. {stories.RULES}

Одна ситуация могла распасться на две темы: раскладка открыла новую, не найдя прежнюю среди похожих по словам, а склейка, сравнивая темы попарно, связи не увидела — она бывает видна только по причине (взлом вызвал сбой, решение вызвало протест, задержание — продолжение дела), а не по словам и не по названиям.
Вход — JSON: stories — самые горячие темы сейчас, id вида S…: name — название; event — ситуация (если определена); whole — у большой темы: самые типичные её новости за всё время, её ситуация — вся тема по name и whole, а не первый эпизод; news — её новости от первой до последней (дата время UTC: что произошло).
Верни pairs — пары тем об одной ситуации: a и b — их id; сначала event_a и event_b — ситуация каждой одной фразой, потом link — как они связаны:
{stories.LINKS}
why — одной фразой, что их связывает. Нужны только пары с same, development, consequence или reaction. Общий участник, ведомство, партия, место или однотипный случай по другому поводу — не дубль. Связь через один эпизод — тоже не дубль: если ситуация одной темы лишь вызвала отдельный эпизод в другой (из-за взрыва на заводе отменили предвыборные митинги), темы разные. Дублей нет — пустой pairs."""

DUPS_SCHEMA = {
    "type": "object",
    "properties": {
        "pairs": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"a": {"type": "string"}, "b": {"type": "string"}, "event_a": {"type": "string"},
                               "event_b": {"type": "string"},
                               "link": {"type": "string", "enum": list(stories.LINK_ENUM)}, "why": {"type": "string"}},
                "required": ["a", "b", "event_a", "event_b", "link", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["pairs"],
    "additionalProperties": False,
}
DUPS_NEWS = 5  # новостей каждой темы — от первой до последней, равномерно

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "findings": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"kind": {"type": "string", "enum": ["foreign"]},
                                           "news": {"type": "array", "items": {"type": "integer"}},
                                           "why": {"type": "string"}, "sure": {"type": "boolean"}},
                            "required": ["kind", "news", "why", "sure"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["id", "findings"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["stories"],
    "additionalProperties": False,
}

ADVICE_PROMPT = f"""Ты настраиваешь раскладку новостей по темам в агрегаторе новостей о Сербии. Правила темы сейчас: {stories.RULES}
Как новость попадает в тему: у видимой темы (от двух изданий) — карточка, ситуация одной фразой, её пишет Haiku и обновляет вместе с названием темы; раскладка (Haiku решает по новости и похожим темам с их карточками: join — в тему, new — новая тема; новость, почти дословно повторяющая уже разложенную, идёт за ней без модели; join с низким сходством или в тему страницы (30 самых горячих) перепроверяет Haiku: называет повод новости и выбирает, как он связан с ситуацией темы — та же ситуация, развитие или эпизод, последствие, реакция (остаётся) или новый случай того же рода, общий участник, другое (уходит в свою тему)), склейка дублей раз в два часа — только пары, где хоть одна тема на странице (Haiku сравнивает ситуации пары и выбирает тот же тип связи), ручные команды.
Вход — JSON: errors — ошибки, найденные проверкой: what — новость, story — тема, в которую она попала, why — почему ей там не место, path — как она туда попала.
Ошибки — за неделю; многие уже исправлены, но правило, которое их пропустило, осталось.
Верни advice — до трёх предложений: pattern — что повторяется в ошибках (не меньше трёх случаев в разных темах), change — что поменять и на каком шаге (правило, промпт раскладки или склейки, порог, перепроверка). Единичную ошибку без закономерности не обобщай. Закономерностей нет — пустой advice."""

ADVICE_SCHEMA = {
    "type": "object",
    "properties": {
        "advice": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}, "change": {"type": "string"}},
                "required": ["pattern", "change"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["advice"],
    "additionalProperties": False,
}

PATHS = {"join": "раскладка", "same": "раскладка", "new": "раскладка", "alone": "раскладка", "unclear": "раскладка",
         "recheck": "перепроверка", "merge": "склейка", "line": "выделение", "move": "команда", "split": "команда",
         "unmerge": "команда", "copy": "копия", "audit": "проверка", "undo": "команда"}


def note_top(state: dict, day: str, heats: dict[str, float]) -> None:
    """Каждая сборка: сюжеты страницы (SHOW_TOP самых горячих) — в state["top"][день] с наибольшей горячестью за день.
    heats — горячесть видимых сюжетов. До 16.11 там был список сюжетов: их горячесть — 0."""
    top = state.setdefault("top", {})
    today = top.get(day, {})
    today = dict.fromkeys(today, 0.0) if isinstance(today, list) else today
    for sid in sorted(heats, key=heats.get, reverse=True)[:stories.SHOW_TOP]:
        today[sid] = round(max(today.get(sid, 0.0), heats[sid]), 2)
    state["top"] = {d: v for d, v in top.items() if d >= day} | {day: today}


def due(state: dict, now: str, tz) -> str:
    """Проверка, которую пора делать, — «день T час» (по Белграду: последний из AUDIT_HOURS, который уже наступил),
    или пустая строка: эту уже сделали, она у модели пакетом или в топе за день ещё никого нет."""
    local = datetime.fromisoformat(now).astimezone(tz)
    day = local.date().isoformat()
    hours = [h for h in AUDIT_HOURS if local.hour >= h]
    if not hours:
        return ""
    slot = f"{day}T{hours[-1]:02d}"
    sent = state.get("batches", {}).get("audit", {}).get("day") == slot  # уже у модели пакетом
    return slot if slot not in state.get("audits", {}) and state.get("top", {}).get(day) and not sent else ""


def arrived(it: dict, sid: str) -> str:
    """Когда новость попала в тему sid (раскладка, склейка, команда) — последний такой шаг её истории."""
    return max((h["t"] for h in it.get("history", []) if h["story"] == sid), default=it["seen"])


def _path(it: dict) -> tuple[str, str]:
    """Как новость попала в свой нынешний сюжет: (шаг для подсчёта, описание для модели)."""
    step = next((h for h in reversed(it.get("history", [])) if h["story"] == it["story"]), {"why": it["verdict"]})
    why = step["why"]
    if why == "merge":
        return "склейка", f"склейка: её сюжет {step.get('from')} влит" + (f", общее событие — {step['event']}" if step.get("event") else "")
    if why == "join":
        return "раскладка", f"раскладка: join, сходство {step.get('sim', 0):.3f}"
    if why == "copy":
        return "копия", f"копия: почти дословный пересказ новости №{step.get('of', '?')}, легла туда же без модели"
    return PATHS.get(why, why), PATHS.get(why, why) + f": {why}"


def todo(state: dict, slot: str) -> tuple[list[str], list[list[str]]]:
    """Что проверять: (темы топа за день, пачки тем для модели). Модель читает только новости, пришедшие в тему
    с прошлой проверки (audit_seen — когда её проверили); тему без новых новостей — нет. Пачка — до AUDIT_BATCH
    новых новостей, большая тема — одна."""
    seen = state.get("audit_seen", {})
    peaks = state["top"][slot[:10]]
    peaks = dict.fromkeys(peaks, 0.0) if isinstance(peaks, list) else peaks
    sids = sorted((sid for sid in peaks if sid in state["stories"]), key=peaks.get, reverse=True)[:stories.SHOW_TOP]
    fresh = {sid: len(new_news(state, sid, seen.get(sid, ""))) for sid in sids}
    chunks, size = [], 0
    for sid in sorted(sids, key=fresh.get):
        n = fresh[sid]
        if not n:
            continue
        if not chunks or size + n > AUDIT_BATCH:
            chunks.append([])
            size = 0
        chunks[-1].append(sid)
        size += n
    return sids, chunks


def new_news(state: dict, sid: str, since: str) -> list[str]:
    """Новости темы, пришедшие в неё после since (ISO; пустая строка — все)."""
    # до 18.11 в audit_seen было число новостей, а не время: такую тему проверяем целиком
    since = since if isinstance(since, str) else ""
    urls = state["stories"][sid]["urls"]
    return [u for u in urls if arrived(state["items"][u], sid) > since
            and (len(urls) < AUDIT_TRUST or _path(state["items"][u])[0] != "раскладка")]


def theme_view(state: dict, sid: str, vectors: dict | None) -> dict:
    """Как модель видит тему: название; у маленькой — карточка; у большой — вместо карточки (она застыла на первом
    эпизоде) самые типичные новости за всё время (stories.whole). 24.11 проверка видела s13840 (всё учредительное
    заседание) как «консультации по формированию комитетов» и находила в ней «чужие» перепалки того же заседания."""
    view = {"name": state.get("names", {}).get(sid, "")}
    if event := stories.merge_event(state, sid):
        view["event"] = event
    if vectors and stories.is_big(state, sid):
        view["whole"] = stories.whole(state, vectors, sid)
    return view


def request(state: dict, chunk: list[str], vectors: dict | None = None) -> str:
    """Запрос проверки пачки тем: новые новости каждой и несколько уже проверенных. Системный промпт — AUDIT_PROMPT."""
    items, seen = state["items"], state.get("audit_seen", {})

    def row(u: str) -> dict:
        return {"n": items[u]["n"], "t": items[u]["seen"][5:16], "source": items[u]["source"],
                "what": items[u].get("what") or items[u]["title"]}

    out = []
    for k, sid in enumerate(chunk):
        new = new_news(state, sid, seen.get(sid, ""))
        known = [u for u in state["stories"][sid]["urls"] if u not in set(new)][-AUDIT_KNOWN:]
        out.append({"id": f"S{k}"} | theme_view(state, sid, vectors)
                   | {"known": [items[u].get("what") or items[u]["title"] for u in known],
                      "news": [row(u) for u in new]})
    return json.dumps({"stories": out}, ensure_ascii=False)


def parts_todo(state: dict, sids: list[str]) -> list[str]:
    """Большие темы топа, состав которых пора разобрать: в них влились части, которых прошлый разбор не видел."""
    seen = state.get("parts_seen", {})
    out = []
    for sid in sids:
        urls = state["stories"][sid]["urls"]
        parts = stories._parts(state, sid)
        if len(urls) >= PARTS_MIN_NEWS and len(parts) >= PARTS_MIN and not parts <= set(seen.get(sid, [])):
            out.append(sid)
    return out


def _core(state: dict, sid: str) -> str:
    """Ядро темы — её собственная часть, а нет её — самая большая."""
    sizes = Counter(state["items"][u]["part"] for u in state["stories"][sid]["urls"])
    return sid if sid in sizes else sizes.most_common(1)[0][0]


def parts_request(state: dict, sid: str, vectors: dict | None = None) -> tuple[str, list[str]]:
    """Запрос разбора состава темы: (содержимое, части по порядку их id P…)."""
    items = state["items"]
    by_part = {}
    for u in state["stories"][sid]["urls"]:
        by_part.setdefault(items[u]["part"], []).append(items[u])
    core = _core(state, sid)
    order = sorted(by_part, key=lambda p: (p != core, -len(by_part[p])))[:PARTS_SHOWN]
    rows = []
    for k, p in enumerate(order):
        news = sorted(by_part[p], key=lambda it: it["seen"])
        what = list(dict.fromkeys((it.get("what") or it["title"]) for it in (news[0], news[-1])))
        rows.append({"id": f"P{k}", "news": len(news), "from": news[0]["seen"][5:10], "to": news[-1]["seen"][5:10],
                     "what": what} | ({"core": True} if p == core else {}))
    content = theme_view(state, sid, vectors) | {"parts": rows}
    return json.dumps(content, ensure_ascii=False), order


def prepare(state: dict, slot: str, now: str, vectors: dict | None = None) -> tuple[list[tuple], dict]:
    """Запросы проверки (новые новости тем топа пачками, затем разбор состава больших тем) и что понадобится finish."""
    sids, chunks = todo(state, slot)
    big = parts_todo(state, sids)
    calls = [(AUDIT_PROMPT, request(state, chunk, vectors), AUDIT_SCHEMA, AUDIT_EFFORT, AUDIT_MODEL, AUDIT_PRICE) for chunk in chunks]
    orders = {}
    for sid in big:
        content, orders[sid] = parts_request(state, sid, vectors)
        calls.append((PARTS_PROMPT, content, PARTS_SCHEMA, AUDIT_EFFORT, AUDIT_MODEL, AUDIT_PRICE))
    page = [sid for sid in stories.hot(state, now) if sid in state["stories"]]  # дубли — среди тем страницы сейчас
    if len(page) >= 2:
        calls.append((DUPS_PROMPT, dups_request(state, page, vectors), DUPS_SCHEMA, AUDIT_EFFORT, AUDIT_MODEL, AUDIT_PRICE))
    return calls, {"day": slot, "sids": sids, "chunks": chunks, "sizes": sizes(state, chunks, now),
                   "big": big, "orders": orders, "page": page if len(page) >= 2 else []}


def dups_request(state: dict, page: list[str], vectors: dict | None = None) -> str:
    """Запрос поиска дублей: темы страницы, у каждой — название, ситуация и DUPS_NEWS новостей от первой до последней
    (у большой ещё whole): причина, связывающая две темы, бывает только в первых новостях («подозревают взлом»)."""
    items, out = state["items"], []
    for k, sid in enumerate(page):
        urls = state["stories"][sid]["urls"]
        step = max((len(urls) - 1) / (DUPS_NEWS - 1), 1)
        picked = list(dict.fromkeys(urls[min(round(j * step), len(urls) - 1)] for j in range(min(DUPS_NEWS, len(urls)))))
        out.append({"id": f"S{k}"} | theme_view(state, sid, vectors)
                   | {"news": [f"{stories._when(items[u]['seen'])}: {items[u].get('what') or items[u]['title']}" for u in picked]})
    return json.dumps({"stories": out}, ensure_ascii=False)


def finish(state: dict, sent: dict, answers: dict[int, dict], usd: float, ask, vectors: dict, now: str) -> dict:
    """Итоги проверки по ответам модели (answers — номер запроса → ответ; ответ мог прийти в другой сборке; сначала
    пачки новых новостей, за ними разбор состава sent["big"]): находки, куда их переносить (place), уверенные —
    исправить сразу (_fix), советы по правилам (сразу, ask(system, content, schema, effort, model, price)), итоги —
    в state["audits"][день T час]. usd — во что обошлись запросы."""
    slot, sids, chunks, sizes_ = sent["day"], sent["sids"], sent["chunks"], sent["sizes"]
    big, orders = sent.get("big", []), sent.get("orders", {})
    day = slot[:10]
    items, by_n = state["items"], {it["n"]: u for u, it in state["items"].items() if it.get("story")}
    reported = set(state.get("audited_news", []))
    sids = [sid for sid in sids if sid in state["stories"]]
    found, taken = [], set()  # taken — новости, уже попавшие в находку этого прогона: повторов в отчёте не будет
    for k, answer in answers.items():
        if k >= len(chunks):
            continue
        chunk = chunks[k]
        for s in answer["stories"]:
            j = s["id"][1:]
            if not (j.isdigit() and int(j) < len(chunk)):
                continue
            sid = chunk[int(j)]
            for f in s["findings"]:
                news = sorted({n for n in f["news"] if n in by_n and items[by_n[n]]["story"] == sid} - taken)
                if news and set(news) - reported:
                    taken |= set(news)
                    found.append({"story": sid, "kind": f["kind"], "news": news, "why": f["why"].strip(), "sure": f["sure"]})
        for sid in chunk:  # проверена; темы пачки без ответа проверим в следующий раз
            state.setdefault("audit_seen", {})[sid] = sizes_[sid]["t"]
    news_total = sum(sizes_[sid]["n"] for k in answers if k < len(chunks) for sid in chunks[k])

    parts_found = []  # разбор состава
    for j, sid in enumerate(big):
        answer = answers.get(len(chunks) + j)
        if answer is None or sid not in state["stories"]:
            continue
        order, core = orders[sid], _core(state, sid)
        state.setdefault("parts_seen", {})[sid] = sorted(order)
        for f in answer["findings"]:
            parts = sorted({order[int(p[1:])] for p in f["parts"] if p[1:].isdigit() and int(p[1:]) < len(order)} - {core})
            news = sorted(it["n"] for u in state["stories"][sid]["urls"] if (it := items[u])["part"] in parts)
            if news:
                parts_found.append({"story": sid, "kind": "foreign", "news": news, "parts": parts,
                                    "why": f["why"].strip(), "sure": f["sure"]})
    # повтор внутри прогона: новость, которую нашли и среди новых, и в чужой части (08.12 №77063 — дважды), остаётся
    # в находке разбора: часть выносится целиком
    in_parts = {(f["story"], n) for f in parts_found for n in f["news"]}
    for f in found:
        f["news"] = [n for n in f["news"] if (f["story"], n) not in in_parts]
    found = [f for f in found if f["news"]] + parts_found

    for f in found:  # как попали — до исправления: после него последний шаг истории — сама проверка
        f["came"] = dict(Counter(_path(items[by_n[n]])[0] for n in f["news"] if n in by_n))
    suspected = {n for f in found if "parts" not in f for n in f["news"]}
    if found:
        usd += verify(state, found, vectors, ask)
    real = [f for f in found if f.get("confirmed", True)]  # перепроверка не ответила — считаем находку, но не уверенной
    names = [{"story": f["story"], "kind": "name", "news": [], "old": _name(state, f["story"]), "name": f["rename"],
              "why": f["why"]} for f in found if not f.get("confirmed", True) and f.get("rename")]
    names = list({f["story"]: f for f in names}.values())  # одно название на тему
    flagged = {n for f in real if "parts" not in f for n in f["news"]}
    paths = Counter(_path(items[by_n[n]])[0] for n in flagged)  # до исправлений: они меняют историю новостей
    # ошибки — для советов по правилам раз в неделю (ADVICE_AT): по одной проверке закономерность не видна, а советы
    # в каждом отчёте повторялись и их не читали. Только подтверждённые перепроверкой
    errors = state.setdefault("audit_errors", [])
    errors += [{"d": day, "what": items[by_n[n]].get("what") or items[by_n[n]]["title"],
                "story": state.get("names", {}).get(f["story"], f["story"]), "why": f["why"],
                "path": _path(items[by_n[n]])[1]} for f in real for n in f["news"][:ADVICE_PER_FINDING] if n in by_n]
    week = (datetime.fromisoformat(day) - timedelta(days=7)).date().isoformat()
    state["audit_errors"] = [e for e in errors if e["d"] > week]
    if real and vectors:
        usd += place(state, real, vectors, ask)
    fixed = 0
    for f in real:
        share = len(f["news"]) / max(len(state["stories"].get(f["story"], {}).get("urls", [])), 1)
        if f["sure"] and not f.get("stay") and share <= AUTO_SHARE:
            _fix(state, f, now, vectors)
            fixed += len(f["done"]["moves"])
    dups = _dups(state, sent, answers, day)
    for f in dups:
        if f["sure"]:
            _fix(state, f, now, vectors)

    advice, weekly = [], slot[11:13] == ADVICE_AT[1] and datetime.fromisoformat(day).weekday() == ADVICE_AT[0]
    if weekly and len(state["audit_errors"]) >= 3:
        errors = [{k: v for k, v in e.items() if k != "d"} for e in state["audit_errors"]]
        answer, usage = ask(ADVICE_PROMPT, json.dumps({"errors": errors}, ensure_ascii=False), ADVICE_SCHEMA,
                            AUDIT_EFFORT, AUDIT_MODEL, AUDIT_PRICE)
        usd += usage["usd"]
        advice = answer["advice"]
    found += names + dups
    before = state.get("audit_found", {}).get(day, [])
    for k, f in enumerate(found, len(before) + 1):  # номера подряд за день: кнопка знает только день
        f["id"] = k
    state["audit_found"] = {d: v for d, v in sorted({**state.get("audit_found", {}), day: before + found}.items())[-AUDIT_DAYS:]}
    # отклонённые перепроверкой — тоже: иначе проверка находила бы их снова в каждом прогоне
    state["audited_news"] = sorted(reported | {n for f in found for n in f["news"]})
    state["audit_seen"] = {sid: n for sid, n in state.get("audit_seen", {}).items() if sid in state["stories"]}
    state["parts_seen"] = {sid: p for sid, p in state.get("parts_seen", {}).items() if sid in state["stories"]}
    real_parts = [f for f in real if "parts" in f]
    state.setdefault("audits", {})[slot] = {"stories": len(sids), "news": news_total,
                                           "checked": sum(len(chunks[k]) for k in answers if k < len(chunks)),
                                           "suspected": len(suspected), "flagged": len(flagged),
                                           "sure": len({n for f in real if f["sure"] and "parts" not in f for n in f["news"]}),
                                           "stay": len({n for f in real if f.get("stay") for n in f["news"]}),
                                           "paths": dict(paths), "big": len(big),
                                           "parts": len(real_parts), "parts_news": sum(len(f["news"]) for f in real_parts),
                                           "parts_suspected": len(parts_found),
                                           "names": len(names), "fixed": fixed,
                                           "dups": len(dups), "dups_merged": sum("done" in f for f in dups),
                                           "usd": round(usd, 4)}
    state["audits"] = dict(sorted(state["audits"].items())[-AUDIT_DAYS * 3:])  # до 22.12 проверок было три в день
    return {"found": found, "advice": advice, "week": week_stats(state, day) if weekly else None}


def run(state: dict, slot: str, ask, now: str, vectors: dict) -> dict:
    """Проверка сразу: запросы (prepare) — к модели один за другим, итоги — finish."""
    calls, sent = prepare(state, slot, now, vectors)
    answers, usd = {}, 0.0
    for k, call in enumerate(calls):
        answers[k], usage = ask(*call)
        usd += usage["usd"]
    return finish(state, sent, answers, usd, ask, vectors, now)


def sizes(state: dict, chunks: list[list[str]], now: str) -> dict[str, dict]:
    """Что увидит модель: тема → {"t": now, "n": сколько новых новостей}."""
    seen = state.get("audit_seen", {})
    return {sid: {"t": now, "n": len(new_news(state, sid, seen.get(sid, "")))} for c in chunks for sid in c}


def _seen_of(state: dict, sid: str, k: int = 3, skip: set[str] = frozenset()) -> list[str]:
    """Несколько новостей темы для модели: первая и последние, кроме skip — новостей самих находок. 24.11 последними
    в s13415 (фонд ПИО) были новости о задержании Бихали, и Haiku на вопрос, к ней ли эти новости, ответил «на месте»:
    тема выглядела как они сами — 30 уверенно чужих новостей остались в теме."""
    urls = [u for u in state["stories"][sid]["urls"] if u not in skip] or state["stories"][sid]["urls"]
    chosen = list(dict.fromkeys([urls[0]] + urls[-(k - 1):]))
    return list(dict.fromkeys(state["items"][u].get("what") or state["items"][u]["title"] for u in chosen))


def place(state: dict, found: list[dict], vectors: dict, ask) -> float:
    """Куда переносить находки: f["target"] — тема, к ситуации которой относятся её новости, или "" — в свою.
    Выбрала ту же тему, где они лежат, — f["stay"]: сама такую находку не исправляем. Возвращает расход, $."""
    import numpy as np

    items, by_n = state["items"], {it["n"]: u for u, it in state["items"].items() if it.get("story")}
    cutoff = max((s["updated"] for s in state["stories"].values()), default="")
    cutoff = (datetime.fromisoformat(cutoff) - timedelta(hours=PLACE_WINDOW_H)).isoformat() if cutoff else ""
    live, owners = [], []
    for sid, s in state["stories"].items():
        if s["updated"] >= cutoff and stories.visible(state, sid):
            for u in s["urls"][-stories.STORY_ITEMS:]:
                if u in vectors:
                    live.append(u)
                    owners.append(sid)
    if not live:
        return 0.0
    matrix = np.stack([vectors[u] for u in live])
    groups = []
    for f in found:
        urls = [by_n[n] for n in f["news"] if n in by_n]
        vs = [vectors[u] for u in urls if u in vectors][:30]
        if not vs:
            continue
        sims = (np.stack(vs) @ matrix.T).max(axis=0)
        best = {}
        for sim, sid in zip(sims, owners):
            if sid != f["story"] and sim >= stories.CANDIDATE_SIM and sim > best.get(sid, 0):
                best[sid] = float(sim)
        cands = [f["story"]] + sorted(best, key=best.get, reverse=True)[:PLACE_CANDIDATES]
        what = list(dict.fromkeys(items[u].get("what") or items[u]["title"] for u in urls))
        step = max(len(what) // PLACE_SHOWN, 1)
        groups.append((f, cands, what[::step][:PLACE_SHOWN]))
    usd = 0.0
    for start in range(0, len(groups), PLACE_BATCH):
        batch = groups[start:start + PLACE_BATCH]
        ids = list(dict.fromkeys(sid for _, cands, _ in batch for sid in cands))
        alias = {sid: f"S{k}" for k, sid in enumerate(ids)}
        found_urls = {}  # тема → новости её находок в этой пачке: модель видит тему без них
        for f, _, _ in batch:
            found_urls.setdefault(f["story"], set()).update(by_n[n] for n in f["news"] if n in by_n)
        content = {"groups": [{"id": f"G{k}", "from": alias[f["story"]], "news": what,
                               "candidates": [alias[c] for c in cands]} for k, (f, cands, what) in enumerate(batch)],
                   "stories": [{"id": alias[sid]} | theme_view(state, sid, vectors)
                               | {"news": _seen_of(state, sid, skip=found_urls.get(sid, set()))} for sid in ids]}
        answer, usage = ask(PLACE_PROMPT, json.dumps(content, ensure_ascii=False), PLACE_SCHEMA, stories.RECHECK_EFFORT,
                            stories.MODEL, None)
        usd += usage["usd"]
        back = {v: k for k, v in alias.items()}
        for g in answer["groups"]:
            j = g["id"][1:]
            if not (j.isdigit() and int(j) < len(batch)):
                continue
            f, cands, _ = batch[int(j)]
            target = back.get(g["target"].strip(), "")
            target = target if target in cands else ""
            f["event"] = g["event"].strip()
            if target == f["story"]:
                f["stay"] = True
            f["target"] = "" if target == f["story"] else target
    return usd


def _dups(state: dict, sent: dict, answers: dict[int, dict], day: str) -> list[dict]:
    """Находки-дубли по ответу DUPS_PROMPT (он — последний запрос проверки): пары тем страницы, связанные одной
    ситуацией (KEEP_LINKS). Остаётся бо́льшая тема (при равенстве — старшая), как в склейке; тема — не больше чем
    в одной паре за проход; пары, разделённые руками (apart), — мимо. f["sure"] — склеиваем сами, кроме пары двух
    больших тем: её только предлагаем, и одну и ту же пару — не чаще раза в AUDIT_DAYS (state["dups_asked"])."""
    page = sent.get("page", [])
    answer = answers.get(len(sent["chunks"]) + len(sent.get("big", []))) if page else None
    if not answer:
        return []
    asked = state.setdefault("dups_asked", {})
    old = (datetime.fromisoformat(day) - timedelta(days=AUDIT_DAYS)).date().isoformat()
    state["dups_asked"] = asked = {k: d for k, d in asked.items() if d > old}
    out, used = [], set()
    for p in answer["pairs"]:
        ia, ib = p["a"][1:], p["b"][1:]
        if p["link"] not in stories.KEEP_LINKS or not (ia.isdigit() and ib.isdigit()):
            continue
        if int(ia) == int(ib) or max(int(ia), int(ib)) >= len(page):
            continue
        a, b = sorted((page[int(ia)], page[int(ib)]), key=lambda sid: int(sid[1:]) if sid[1:].isdigit() else 0)
        if a not in state["stories"] or b not in state["stories"] or {a, b} & used or stories._apart(state, a, b):
            continue
        sure = not (stories.is_big(state, a) and stories.is_big(state, b))
        if not sure and f"{a}|{b}" in asked:
            continue
        used |= {a, b}
        asked[f"{a}|{b}"] = day
        keep, gone = (b, a) if len(state["stories"][b]["urls"]) > len(state["stories"][a]["urls"]) else (a, b)
        out.append({"story": keep, "kind": "dup", "gone": gone, "news": [], "into": _name(state, keep), "old": _name(state, gone),
                    "event": f"{p['event_a'].strip()} | {p['event_b'].strip()}", "link": p["link"],
                    "why": p["why"].strip(), "sure": sure})
    return out


def verify(state: dict, found: list[dict], vectors: dict | None, ask) -> float:
    """Перепроверка находок (VERIFY_PROMPT): у каждой — до VERIFY_SHOWN новостей, повод и связь с ситуацией темы.
    f["confirmed"] — большинство перепроверенных новостей уходит (связь не из KEEP_LINKS); уверенной находка остаётся,
    только если уходят все. Отклонённая с названием от модели (тема не закреплена вручную) — f["rename"]. Находка без
    ответа — не уверенная (сама не исправится). Возвращает расход, $."""
    import numpy as np

    items, vectors = state["items"], vectors or {}
    by_n = {it["n"]: u for u, it in items.items() if it.get("story")}
    groups, sure_before = [], {}
    for f in found:
        sure_before[id(f)], f["sure"] = f["sure"], False  # пока перепроверка не подтвердила
        urls = [by_n[n] for n in f["news"] if n in by_n]
        if urls:
            step = max(len(urls) // VERIFY_SHOWN, 1)
            groups.append((f, urls[::step][:VERIFY_SHOWN], set(urls)))
    usd = 0.0
    for start in range(0, len(groups), VERIFY_BATCH):
        batch = groups[start:start + VERIFY_BATCH]
        sids = list(dict.fromkeys(f["story"] for f, _, _ in batch))
        alias = {sid: f"S{k}" for k, sid in enumerate(sids)}
        skip = {}
        for f, _, own in batch:
            skip.setdefault(f["story"], set()).update(own)
        rows, ids = [], []
        for k, (f, shown, own) in enumerate(batch):
            rest = [u for u in state["stories"][f["story"]]["urls"] if u not in own and u in vectors]
            matrix = np.stack([vectors[u] for u in rest]) if rest else None
            news = []
            for j, u in enumerate(shown):
                row = {"id": f"N{j}", "title": items[u]["title"], "what": items[u].get("what") or ""}
                if matrix is not None and u in vectors:
                    sims = matrix @ vectors[u]
                    best = int(sims.argmax())
                    row["near"] = items[rest[best]].get("what") or items[rest[best]]["title"]
                news.append(row)
            rows.append({"id": f"G{k}", "story": alias[f["story"]], "claim": f["why"], "news": news})
            ids.append([items[u]["n"] for u in shown])
        content = {"stories": [{"id": alias[sid]} | theme_view(state, sid, vectors or None)
                               | {"news": _seen_of(state, sid, k=4, skip=skip.get(sid, set()))} for sid in sids],
                   "groups": rows}
        answer, usage = ask(VERIFY_PROMPT, json.dumps(content, ensure_ascii=False), VERIFY_SCHEMA, AUDIT_EFFORT,
                            AUDIT_MODEL, AUDIT_PRICE)
        usd += usage["usd"]
        for g in answer["groups"]:
            j = g["id"][1:]
            if not (j.isdigit() and int(j) < len(batch)):
                continue
            f, shown, _ = batch[int(j)]
            links = {}
            for x in g["news"]:
                i = x["id"][1:]
                if i.isdigit() and int(i) < len(shown):
                    links[ids[int(j)][int(i)]] = [x["link"], x["event"].strip()]
            if not links:
                continue
            leave = sum(link not in stories.KEEP_LINKS for link, _ in links.values())
            f["checked"] = links  # номер новости → [связь, повод]
            f["confirmed"] = leave * 2 > len(links)
            f["sure"] = sure_before[id(f)] and leave == len(links)
            name = stories.clean_name(g["name"])
            if not f["confirmed"] and name and f["story"] not in state.get("pinned", {}) and name != _name(state, f["story"]):
                f["rename"] = name if len(name) <= NAME_MAX else name[:NAME_MAX].rsplit(" ", 1)[0]
    return usd


def week_stats(state: dict, day: str) -> dict:
    """Итоги проверки за 7 дней по day включительно (для недельной сводки) и за 7 дней до них — для сравнения."""
    end = datetime.fromisoformat(day)

    def runs(back: int) -> list[dict]:
        lo = (end - timedelta(days=back + 6)).date().isoformat()
        hi = (end - timedelta(days=back)).date().isoformat()
        return [a for slot, a in state.get("audits", {}).items() if lo <= slot[:10] <= hi]

    now, prev = runs(0), runs(7)
    lo = (end - timedelta(days=6)).date().isoformat()
    found = [f for d, v in state.get("audit_found", {}).items() if d >= lo for f in v]
    real = [f for f in found if f.get("kind") not in ("name", "dup") and f.get("confirmed", True)]
    stories_ = Counter()
    for f in real:
        stories_[_name(state, f["story"])] += len(f["news"])
    came = Counter()
    for f in real:
        came.update(f.get("came", {}))

    def total(rs: list[dict], key: str) -> int:
        return sum(a.get(key, 0) for a in rs)

    return {"from": lo, "to": day, "runs": len(now), "news": total(now, "news"), "usd": sum(a.get("usd", 0) for a in now),
            "suspected": sum(a.get("suspected", a.get("flagged", 0)) for a in now), "flagged": total(now, "flagged"),
            "parts": total(now, "parts"), "parts_news": total(now, "parts_news"), "fixed": total(now, "fixed"),
            "stay": total(now, "stay"), "names": total(now, "names"),
            "dups": total(now, "dups"), "dups_merged": total(now, "dups_merged"),
            "undone": sum(1 for f in found if "undone" in f),
            "by_hand": sum(1 for f in found if "done" in f and not f.get("sure") and f.get("kind") not in ("name", "dup")),
            "prev": (total(prev, "flagged") / max(total(prev, "news"), 1) * 100)
            if prev and all("suspected" in a for a in prev) else None,
            "came": dict(came.most_common()), "top": stories_.most_common(3)}


def _remedy(state: dict, finding: dict) -> tuple[str, str]:
    """Как убрать находку: есть тема, куда её нести (place), — ("to", тема); вся часть пришла склейкой —
    ("unmerge", часть); находка — ровно одна часть — ("split", часть); иначе ("move", "") — новости находки вместе
    в новый сюжет."""
    if finding.get("target") in state["stories"] and finding["target"] != finding["story"]:
        return "to", finding["target"]
    items = state["items"]
    news = set(finding["news"])
    parts = {it["part"] for it in items.values() if it.get("story") and it["n"] in news}
    if len(parts) > 1 and set(finding.get("parts", [])) == parts:  # разбор состава: несколько целых частей
        return "split", ",".join(sorted(parts))
    if len(parts) == 1:
        part = parts.pop()
        whole = {it["n"] for it in items.values() if it.get("story") == finding["story"] and it["part"] == part}
        if whole == news and part != finding["story"]:
            merged = any(m["gone"] == part for m in state.get("merges", []))
            return ("unmerge", part) if merged else ("split", part)
    return "move", ""


def _fix(state: dict, f: dict, now: str, vectors: dict | None = None) -> str:
    """Убрать находку: новости, всё ещё лежащие в её теме, и их копии — туда, куда велит _remedy. Что сделано —
    в f["done"] (откуда каждая новость ушла и какие запреты склейки добавлены): по нему _undo вернёт как было."""
    items, vectors = state["items"], vectors or {}
    by_n = {it["n"]: u for u, it in items.items() if it.get("story")}
    source = f["story"]
    label = f"{f['id']}: " if "id" in f else ""
    if f.get("kind") == "dup":  # дубль — как /merge: тема gone целиком в тему story; «Вернуть» — unmerge
        gone = f["gone"]
        if source not in state["stories"] or gone not in state["stories"]:
            return f"{label}одной из тем {source}, {gone} уже нет"
        if stories._apart(state, source, gone):
            return f"{label}{gone} и {source} разделены руками — не склеиваю"
        size = len(state["stories"][gone]["urls"])
        stories.join(state, source, gone, now, f["event"], f["link"])
        state["merge_again"] = sorted(set(state.get("merge_again", [])) | {source})
        f["done"] = {"t": now, "how": "dup", "to": source, "moves": [], "apart": []}
        return f"{label}{gone} ({size} новостей) влит в {source}"
    if f.get("kind") == "name":  # название — как rename с названием: закреплено, модель его не меняет
        if source not in state["stories"]:
            return f"{label}темы {source} уже нет"
        f["done"] = {"t": now, "how": "name", "to": source, "moves": [], "apart": [],
                     "was": state.get("names", {}).get(source), "pinned": state.get("pinned", {}).get(source)}
        if not stories.is_big(state, source):
            state.get("cards", {}).pop(source, None)
        state.setdefault("names", {})[source] = f["name"]
        state.setdefault("pinned", {})[source] = f["name"]
        state.setdefault("named_t", {})[source] = now
        state.setdefault("named_at", {})[source] = len(state["stories"][source]["urls"])
        return f"{label}{source} назван «{f['name']}» и закреплён"
    urls = [by_n[n] for n in f["news"] if n in by_n and items[by_n[n]]["story"] == source]
    if not urls:
        return f"{label}уже не в {source}"
    ns = {items[u]["n"] for u in urls}
    urls += [u for u in state["stories"][source]["urls"] if u not in urls and (h := items[u].get("history"))
             and h[-1]["why"] == "copy" and h[-1].get("of") in ns]  # копии идут за оригиналом
    moves = [[u, source, items[u]["part"]] for u in urls]
    apart = len(state.get("apart", []))
    how, part = _remedy(state, {**f, "news": [items[u]["n"] for u in urls]})
    if how == "to":
        whole = {p for p in {items[u]["part"] for u in urls}
                 if all(items[v]["part"] != p or v in urls for v in state["stories"][source]["urls"])}
        for u in urls:  # целые части переезжают как есть, отдельные новости — в ближайшую часть темы
            keep = items[u]["part"] if items[u]["part"] in whole else (
                stories._nearest_part(state, part, vectors[u], vectors) if u in vectors else part)
            stories.move(state, u, part, now, part=keep, why="audit")
        sid = part
        if source in state["stories"]:
            state.setdefault("apart", []).append([sorted(stories._parts(state, sid)), sorted(stories._parts(state, source))])
    elif how == "unmerge":
        sid = stories.unmerge(state, part, now)
    elif how == "split":
        sid = stories.split(state, part.split(","), now)
    else:
        sid = stories.move(state, urls[0], None, now, why="audit")
        for u in urls[1:]:
            stories.move(state, u, sid, now, part=sid, why="audit")
        if source in state["stories"]:
            state.setdefault("apart", []).append([[sid], sorted(stories._parts(state, source))])
    f["done"] = {"t": now, "how": how, "to": sid, "moves": moves, "apart": state.get("apart", [])[apart:]}
    return f"{label}{', '.join('№' + str(items[u]['n']) for u in urls)} → {sid}"


def _undo(state: dict, f: dict, now: str) -> str:
    """Вернуть исправленную находку: новости — в тему и часть, откуда их вынесли; запреты склейки, добавленные
    исправлением, — снять."""
    items, back = state["items"], []
    if f["done"]["how"] == "dup":
        f["undone"] = now
        if not any(m["gone"] == f["gone"] for m in state.get("merges", [])):
            return f"{f['id']}: склейки {f['gone']} в журнале нет"
        sid = stories.unmerge(state, f["gone"], now)
        return f"{f['id']}: «{f['old']}» снова отдельной темой ({sid}), склейка её с {f['story']} не соединит"
    if f["done"]["how"] == "name":
        sid, was, pinned = f["story"], f["done"]["was"], f["done"]["pinned"]
        f["undone"] = now
        if sid not in state["stories"]:
            return f"{f['id']}: темы {sid} уже нет"
        if was:
            state.setdefault("names", {})[sid] = was
        if pinned:
            state.setdefault("pinned", {})[sid] = pinned
        else:  # до кнопки название давала модель — пусть назовёт в ближайшей сборке
            state.get("pinned", {}).pop(sid, None)
            state.setdefault("named_t", {})[sid] = ""
            state.setdefault("named_at", {})[sid] = 0
        return f"{f['id']}: {sid} снова «{was or '—'}»" + ("" if pinned else ", название — снова за моделью")
    for u, story, part in f["done"]["moves"]:
        it = items.get(u)
        if it and it["story"] and it["story"] != story:
            stories.move(state, u, story, now, part=part, why="undo")
            back.append(it["n"])
    added = f["done"]["apart"]
    state["apart"] = [p for p in state.get("apart", []) if p not in added]
    f["undone"] = now
    if not back:
        return f"{f['id']}: возвращать нечего — новостей уже нет там, куда их вынесли"
    return f"{f['id']}: вернула {', '.join(f'№{n}' for n in back[:20])}{' и др.' if len(back) > 20 else ''} в {f['story']}"


def apply_fix(state: dict, day: str, which, now: str, vectors: dict | None = None) -> str:
    """Кнопка отчёта: which — номер находки дня или "sure" — все уверенные. Исправленную сама находку кнопка
    возвращает (_undo), остальные — исправляет (_fix). Находка, чьих новостей в теме уже нет (убрали руками,
    ушли склейкой), — мимо; часть новостей ушла — выносим оставшиеся. Вынесенное склейка обратно не вернёт
    (state["apart"]). Возвращает итог для ответа в Telegram."""
    found = state.get("audit_found", {}).get(day)
    if found is None:
        raise ValueError(f"находок за {day} нет: проверки не было или она уже забыта")
    if which == "sure":
        todo = [f for f in found if f.get("sure") and f.get("confirmed", True) and "done" not in f]
    else:
        todo = [f for f in found if f["id"] == which]
    if not todo:
        raise ValueError("уверенных находок нет" if which == "sure" else f"находки {which} за {day} нет")
    done = []
    for f in todo:
        if "undone" in f:
            done.append(f"{f['id']}: уже вернули")
        elif "done" in f:
            done.append(_undo(state, f, now))
        else:
            done.append(_fix(state, f, now, vectors))
    return (f"находки {day[8:10]}.{day[5:7]}: " if which == "sure" else "") + "; ".join(done)


def report(state: dict, slot: str, result: dict) -> list[dict]:
    """Сообщения в Telegram ({"text", "buttons"}), коротко: итог одной строкой, исправленное (кнопка «Вернуть»),
    сомнительное (кнопка «Убрать», можно не трогать) — по строке на находку; раз в неделю — советы по правилам.
    Ничего не нашлось и советов нет — ничего не шлём. Кнопка шлёт боту fix:<день>:<номер находки>."""
    a, day = state["audits"][slot], slot[:10]
    by_n = {it["n"]: it for it in state["items"].values() if it.get("n") is not None}
    found = [f for f in result["found"] if all(n in by_n for n in f["news"])]  # новости могли забыться до отчёта
    # отклонённые перепроверкой и те, где раскладчик за то, что на месте (две модели разошлись), — не показываем:
    # 08.12 из 8 таких ни одна не была ошибкой. Они — в итогах (state["audits"]) и в недельной сводке
    names = [f for f in found if f.get("kind") == "name" and "done" not in f]
    dups = [f for f in found if f.get("kind") == "dup"]
    found = [f for f in found if f.get("kind") not in ("name", "dup") and f.get("confirmed", True) and not f.get("stay")]
    messages = []
    if found or names or dups:
        before = [v for d, v in sorted(state["audits"].items()) if d < slot and "suspected" in v]
        share = a["flagged"] / max(a["news"], 1) * 100
        head = (f"Проверка тем {day[8:10]}.{day[5:7]}, {slot[11:13]}:00 · ≈ ${a['usd']:.2f}\n"
                f"Прочитала {a['news']} новых новостей в {a['checked']} темах"
                + (f", разобрала состав больших ({a['big']})" if a.get("big") else "")
                + f". Заподозрила {a['suspected']}, после перепроверки чужих {a['flagged']} ({share:.1f}%"
                + (f", в прошлый раз {before[-1]['flagged'] / max(before[-1]['news'], 1) * 100:.1f}%" if before else "") + ").")
        done = [f for f in found if "done" in f]
        left = [f for f in found if "done" not in f]
        lines, k = [], 0  # (строка, кнопка или None, ссылка — отдельной строкой под ней)
        if done:
            lines.append(("\nИсправила сама — ошиблась, нажми «Вернуть»:", None, ""))
            for f in done:
                k += 1
                to = f["done"]["to"]
                where = f"«{_name(state, to)}»" if f["done"]["how"] == "to" else "отдельная тема"
                lines.append((f"{k}. «{_name(state, f['story'])}» → {where}: {_short(f, by_n)} — {f['why']}",
                               {"text": f"Вернуть {k}", "data": f"fix:{day}:{f['id']}"}, _link(state, f, by_n)))
        if left:
            lines.append(("\nНе уверена, оставила — можно не трогать:", None, ""))
            for f in left:
                k += 1
                lines.append((f"{k}. «{_name(state, f['story'])}»: {_short(f, by_n)} — {f['why']}",
                               {"text": f"Убрать {k}", "data": f"fix:{day}:{f['id']}"}, _link(state, f, by_n)))
        if [f for f in dups if "done" in f]:
            lines.append(("\nСклеила дубли в топе — ошиблась, нажми «Вернуть»:", None, ""))
            for f in dups:
                if "done" in f:
                    k += 1
                    lines.append((f"{k}. «{f['old']}» → «{f['into']}» — {f['why']}",
                                   {"text": f"Вернуть {k}", "data": f"fix:{day}:{f['id']}"}, _link(state, f, by_n)))
        if [f for f in dups if "done" not in f]:
            lines.append(("\nПохоже на дубли, но обе темы большие — склеить?", None, ""))
            for f in dups:
                if "done" not in f:
                    k += 1
                    lines.append((f"{k}. «{f['old']}» и «{f['into']}» — {f['why']}",
                                   {"text": f"Склеить {k}", "data": f"fix:{day}:{f['id']}"}, _link(state, f, by_n)))
        if names:
            lines.append(("\nНазвание уже темы — новости на месте, а название их не покрывает:", None, ""))
            for f in names:
                k += 1
                lines.append((f"{k}. «{f['old']}» → «{f['name']}»",
                               {"text": f"Назвать {k}", "data": f"fix:{day}:{f['id']}"}, _link(state, f, by_n)))
        cur, buttons = head, []
        for line, button, link in lines:
            line = line[:MESSAGE // 2] + (f"\n   {link}" if link else "")  # обрезаем находку, ссылку — нет
            if len(cur) + len(line) + 1 > MESSAGE:
                messages.append({"text": cur, "buttons": _rows(buttons)})
                cur, buttons = line.lstrip("\n"), []
            else:
                cur += "\n" + line
            if button:
                buttons.append(button)
        messages.append({"text": cur, "buttons": _rows(buttons)})
    if result.get("week"):  # раз в неделю — сводка для сведения, без кнопок
        messages += [{"text": m} for m in _split(_week_text(result["week"], result["advice"]))]
    if len(messages) > REPORT_MAX:
        cut = len(messages) - REPORT_MAX + 1
        messages = messages[:REPORT_MAX - 1] + [{"text": f"…и ещё {cut} сообщений: больше {REPORT_MAX} за проверку не шлём."}]
    return messages


def _name(state: dict, sid: str) -> str:
    return state.get("names", {}).get(sid) or sid


def _short(f: dict, by_n: dict) -> str:
    """Новости находки коротко: до трёх — номерами, больше — первые три и сколько ещё."""
    shown = ", ".join(f"№{n}" for n in f["news"][:3])
    return shown if len(f["news"]) <= 3 else f"{shown} и ещё {len(f['news']) - 3}"


def _link(state: dict, f: dict, by_n: dict) -> str:
    """Ссылка на первую новость находки — на странице темы, где она лежит сейчас (исправленная уже переехала).
    У темы из одного издания страницы нет — тогда без ссылки."""
    sid = by_n[f["news"][0]]["story"] if f["news"] else f["story"]  # у находки-названия новостей нет — страница темы
    if sid not in state["stories"] or not stories.visible(state, sid):
        return ""
    return f"{PLOT_URL}{sid}/" + (f"#n{f['news'][0]}" if f["news"] else "")


def _week_text(w: dict, advice: list[dict]) -> str:
    """Недельная сводка проверки: сколько читала, сколько чужого нашлось и подтвердилось, что исправлено, откуда
    ошибки, в каких темах их больше всего; закономерности (советы модели) — по строке."""
    share = w["flagged"] / max(w["news"], 1) * 100
    lines = [f"Проверка тем за неделю {w['from'][8:10]}.{w['from'][5:7]}–{w['to'][8:10]}.{w['to'][5:7]} · ≈ ${w['usd']:.2f}",
             f"Проверок {w['runs']}, прочитано {w['news']} новых новостей.",
             f"Заподозрено {w['suspected']}, после перепроверки чужих {w['flagged']} — {share:.1f}% новостей"
             + (f" (неделей раньше {w['prev']:.1f}%)" if w["prev"] is not None else "") + "."]
    if w["parts"]:
        lines.append(f"В больших темах чужих частей {w['parts']} ({w['parts_news']} новостей).")
    lines.append(f"Исправлено само {w['fixed']}, вернули кнопкой {w['undone']}, убрали кнопкой {w['by_hand']}; "
                 f"раскладчик был против — {w['stay']}.")
    if w["names"]:
        lines.append(f"Предложено названий: {w['names']}.")
    if w["dups"]:
        lines.append(f"Дублей в топе: {w['dups']}, склеено само {w['dups_merged']}.")
    if w["came"]:
        total = sum(w["came"].values())
        lines.append("Откуда чужое: " + ", ".join(f"{k} {v * 100 // total}%" for k, v in w["came"].items()) + ".")
    if w["top"]:
        lines.append("Больше всего в темах: " + "; ".join(f"«{name}» — {n}" for name, n in w["top"]) + ".")
    if advice:
        lines.append("\nЧто повторяется:")
        lines += [f"• {tip['pattern']} → {tip['change']}" for tip in advice]
    return "\n".join(lines)


def _rows(buttons: list[dict]) -> list[list[dict]]:  # по три в ряд
    return [buttons[k:k + 3] for k in range(0, len(buttons), 3)]


def _split(text: str) -> list[str]:
    """Длинное — на сообщения до MESSAGE знаков, по строкам."""
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > MESSAGE:
            out, cur = out + ([cur] if cur else []) + [line[:MESSAGE]], ""
            line = line[MESSAGE:]
        if len(cur) + len(line) + 1 > MESSAGE:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{line}" if cur else line
    return out + ([cur] if cur else [])
