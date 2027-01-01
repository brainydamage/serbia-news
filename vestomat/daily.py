"""Vestomat Daily — сводка за сутки в Telegram-канал @vestomat_daily (https://t.me/vestomat_daily).

Раз в день, первой сборкой после AT часов по Белграду (и не позже UNTIL), stories_live.run зовёт post(): главные темы
за сутки (с AT вчера). Кандидаты — CANDIDATES тем, о которых писали больше всего изданий (не меньше MIN_OUTLETS и не
меньше MIN_SIDES основных сторон из четырёх); из них Sonnet одним запросом выбирает до TOP самых важных и ставит по
важности, а не по шуму. Он же пишет под каждой темой, что произошло за день, и для
каждой стороны (критичные к SNS, крупные порталы, государственные, близкие к SNS) выбирает самый показательный
заголовок. Подача — таблицей: сторона и издание — и этот заголовок со ссылкой на статью; молчавшая сторона — «не писали».
Толкований подачи от модели в посте нет: читатель сравнивает заголовки сам.
Внизу — ссылка на сайт. Свёрнутый блок «Ещё N темы дня» (MORE) выключен: MORE = 0.

Пост — rich message Telegram (Bot API 10.1+, sendRichMessage: заголовки, таблицы, цитаты, до 32768 знаков). Вместе с
ним сборка отдаёт простой вариант (HTML sendMessage, до 4096 знаков): его worker шлёт, если rich не прошёл.

Отправляет worker/ (POST /daily, тот же бот, что шлёт жалобы): в канал DAILY_CHAT_ID, а пока он не задан — черновиком
в чат жалоб. Одну сводку за день worker отправляет один раз, даже если сборка пришлёт её снова (кэш сюжетов пропал).
Готовый текст лежит в состоянии сюжетов (state["daily"]): не дошёл до Telegram — следующая сборка шлёт его же, не
спрашивая модель заново.

Сводку за любой день сейчас — запуск сборки руками с днём: gh workflow run build -f daily_day=2026-11-25
(или «Run workflow» на GitHub, поле daily_day). Ручной запуск шлёт черновик в чат жалоб — посмотреть новое
оформление; с daily_reask — ещё и спросит модель заново (проверить промпт; ≈13 центов); с daily_to=channel — в канал, а если пост за этот день там уже есть, правит его, а не шлёт второй. Ответ модели за день хранится, пост из него собирается заново — повтор не стоит нового запроса.

    .venv/bin/python -m vestomat.daily [stories.json] [archive.json]   — локально: какие темы попали бы в сводку сейчас и что
                                                                 увидела бы модель, без запроса к ней и без отправки
"""
import html
import json
import os
import re
import sys
import traceback
from datetime import date, datetime, time, timedelta, timezone

import numpy as np

from vestomat import stories, translate

AT, UNTIL = 20, 23  # часы по Белграду: с AT:00 до UNTIL:59; сборки позже нет — день без сводки
TOP = 5  # тем в сводке, не больше; в тихий день кандидатов может быть меньше
CANDIDATES = 12  # из стольких самых обсуждаемых тем модель выбирает TOP: с запасом для важных, но тихих тем
MIN_OUTLETS = 10  # тема, о которой за сутки писали меньше изданий, — не в сводку
MIN_SIDES = 3  # и о которой писали меньше основных сторон (SIDES): тема одной стороны — её повестка, а не новость дня
SHOWN = 6  # сколько новостей каждой стороны видит модель: самые типичные для темы, по одной на издание
KEEP_DAYS = 7
LIMIT = 3900  # Telegram берёт до 4096 знаков текста (без разметки); лишние темы с конца — прочь
SIDES = ["independent", "mainstream", "state", "progov"]  # порядок как на страницах тем (themes.state.SR_SPECTRUM)
SIDE_NAMES = {"independent": "критичные к SNS", "mainstream": "крупные порталы", "state": "государственные",
              "progov": "близкие к SNS"}
SITE = "https://vestomat.rs/ru/#teme"
# «Ещё сегодня»: ссылка — на самую типичную для темы новость (ближе всех по смыслу к остальным — обычно самое сухое
# изложение) среди изданий со спокойным тоном, без порядка между ними: издание выбирает сама новость, а не мы. В одном
# посте издания не повторяются. Спокойных среди писавших нет — от первой писавшей стороны NEUTRAL. Не Pink и не Telegraf
# с «новым ударом по империи»
CALM = {"Beta", "Politika", "RTS", "Dnevnik", "Euronews Srbija", "N1", "Blic", "Tanjug"}
NEUTRAL = ["mainstream", "state", "independent", "progov"]
NBSP = "\u00a0"  # кружок не отрывается от издания, название стороны не рвётся при переносе строки
MORE = 0  # «Ещё N темы дня»: столько кандидатов, не вошедших в топ, свёрнуто внизу; 0 — блока нет (убран 29.11: 5 так 5)
VERSION = 2  # вид ответа модели: 2 — в таблице заголовки, которые выбрала модель (с 26.11; 1 — её пометки о подаче)
FOLD = True  # таблица подачи свёрнута под «Источники» (<details>): пост короче; False — таблица видна сразу
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября",
          "декабря"]
DAYS = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]

PROMPT = """Ты пишешь вечернюю сводку новостей Сербии за день для Telegram-канала на русском языке. Читатели — русскоязычные люди, живущие в Сербии или следящие за ней.
Вход — JSON: themes — самые обсуждаемые темы дня, id вида T…: name — название темы; outlets — сколько изданий писали о ней за сутки; sides — заголовки и пересказы новостей темы за сутки по сторонам: independent — издания, критичные к SNS (правящей партии), mainstream — крупные порталы, state — государственные СМИ, progov — издания, близкие к SNS. Стороны, которой нет, о теме за день не писали.
Выбери до 5 самых важных тем и верни их в порядке важности, самую важную первой. Важность — не число публикаций, а значение для страны и для жизни людей в Сербии: власть и политика, суды и громкие дела, законы и решения, экономика и цены, безопасность, протесты, крупные происшествия и их последствия. Число изданий — подсказка, а не правило. Криминальная хроника, частная трагедия или скандал без общественного значения — только если важнее за день ничего нет. Если две темы — про одну и ту же ситуацию, бери одну.
У темы может быть yesterday — её уже показывали в сводке вчера, там написано то, что в yesterday (true — текста нет). Новое — это факт, которого во вчерашнем тексте нет: решение, имя, число, виновный, итог. Уточнение вчерашнего («переводят» → «перевели»), подробности того же события и повтор другими словами — не новое. Если нового нет, тему не выбирай, сколько бы изданий о ней ни писало; исключение — когда важнее за день ничего нет.
Для каждой выбранной темы верни:
- new — только для тем с yesterday: одно предложение — какой именно факт сегодня нов по сравнению со вчерашним текстом; нового нет — пустая строка. Для остальных тем — пустая строка.
- what — что произошло за день, одно-два коротких предложения, до 220 знаков. Факты, которые подтверждают разные стороны, без оценок. Только то, что прямо сказано в заголовках и пересказах этой темы во входе: каждое число, имя, должность, дата и причина — оттуда. Не добавляй фон, причины, последствия и прогнозы от себя, не домысливай, чего в заголовках нет; если стороны расходятся в фактах — напиши только то, в чём они сходятся. Заголовков мало — пиши короче, не дополняй. Имена — как принято по-русски («Вучич», «Скупщина»), сербские названия изданий и партий — латиницей.
- sides — для каждой стороны, которая писала о теме: side — сторона (independent, mainstream, state, progov), pick — номер заголовка из её списка (число в квадратных скобках), который лучше всего показывает, как эта сторона подала тему: что выносит вперёд, кого цитирует, как называет событие. Если у стороны все заголовки одинаково сухие — самый информативный. Не бери заголовки-видео без смысла, «онлайн»-ленты и заголовки, по которым непонятно, о чём речь.
Без кавычек вокруг ответа, без хэштегов и эмодзи."""
SCHEMA = {
    "type": "object",
    "properties": {
        "themes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "what": {"type": "string"},
                    "new": {"type": "string"},
                    "sides": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"side": {"type": "string", "enum": SIDES}, "pick": {"type": "integer"}},
                            "required": ["side", "pick"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["id", "what", "new", "sides"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["themes"],
    "additionalProperties": False,
}
# одна в день (вход ~20 тыс. токенов). До 22.12 писал Opus 5.5 (≈13 центов), теперь Sonnet — вдвое дешевле:
# строгий максимум на всё — $2 в день (budget.py)
MODEL = "claude-sonnet-5-6"
PRICE = (2.0, 10.0)  # вход / выход за 1M токенов, $
EFFORT = "medium"

# Короткая сводка: 2–4 предложения для команды бота «/news» (worker/): её видит только тот, кто спросил. Пишет Opus — раз в
# день по готовым текстам тем (what), сам новостей не ищет: ≈3–5 центов. Примеры — пробы, которые выбрал редактор сайта
SHORT_MODEL = "claude-opus-5-6"
SHORT_PRICE = (4.0, 20.0)
SHORT_LIMIT = 500  # знаков; длиннее — лишние предложения с конца прочь
SHORT_PROMPT = """Ты пересказываешь главные новости Сербии за день в чате русскоязычных белградцев — как человек, который весь день читал новости и коротко рассказывает своим.
Вход — JSON: темы дня по важности: name — название, what — что произошло.
Возьми две темы, самое большее три, — те, о которых и правда стоит рассказать своим; остальные пропусти совсем, даже одним словом. Напиши 2–4 коротких предложения, до 350 знаков на всё. О теме — одна суть: кто что сделал и чем это обернулось; должности, названия комитетов, источники и процедуры выбрось, если без них понятно.

Стиль: сухо, коротко, разговорно. Всё строчными буквами, и имена тоже; аббревиатуры латиницей — как во входе. Пиши, как рассказывают вслух, а не как заголовки, соединённые «тем временем» и «а также». Сначала факт, сразу за ним — короткая шпилька: ирония над тем, как это выглядит, над совпадением, суммой или наглостью. На весь текст — одна-две, хотя бы одна, если есть тема, где она уместна. Без мата, эмодзи, хэштегов, приветствий, заголовков и выводов в конце. Каламбуров и натужных шуток не надо: шпилька сухая, в несколько слов.
Если новость о погибших, раненых, болезни или чужой беде — никаких шуток во всём предложении о ней, спокойно и по-человечески.

Факты — только из входа: каждое число, имя, причина и действие. Ничего не добавляй и не объясняй от себя, цитат не придумывай. Шутить можно над тем, что произошло, но шутка не должна звучать как новый факт. Кто сейчас у власти, а кто нет, по памяти не пиши: в стране сменилась власть, и то, что ты помнишь, устарело. «Правящая», «оппозиционная», «бывший», «действующий» — только если так сказано во входе. Обвинение остаётся обвинением: «подозревают», «требуют», а не «виноват». Человек, далёкий от сербской политики, должен понять, о чём речь.

Примеры стиля (факты из них не бери):
<пример>итак, у сербии новый президент: радомир саичич, 84,75%. явка, правда, 33%, то есть две трети страны решили не вставать с дивана. поздравили уже все: зеленский, китай, патриарх и даже вулин (этот не удержался и назвал явку унизительно низкой)</пример>
<пример>в скупштине считали экспо: потратили уже 1,37 млрд евро, а отменить будет стоить от 69 до 90+ млн. малый, который там за главного, на заседание не пришёл. студенты требуют распустить биа и открыть досье, а снс требует уволить весь совет REM за цензуру (да, та самая снс)</пример>
<пример>в бариче начали выплачивать помощь после взрыва: по 242 840 динаров, пока на 262 домохозяйства. и там же объявился мошенник: представляется красным крестом, обещает 12 000 евро и просит 500 вперёд. если у вас там есть знакомые, предупредите</пример>"""
# статус, которого нет во входе, модель берёт из памяти, а она отстала: 30.12 назвала СНС правящей — после выборов 25 октября
SHORT_STATUS = ["правящ", "оппозици", "бывш", "экс-", "действующ", "нынешн"]
SHORT_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
                "additionalProperties": False}


def _when(it: dict) -> str:
    return it.get("published", it["seen"])


def window(now: str, tz) -> tuple[str, str, str] | None:
    """(день сводки, начало и конец суток в UTC), если сейчас время сводки (AT–UNTIL по Белграду); иначе None.
    Ручной запуск сборки с днём (DAILY_DAY=ГГГГ-ММ-ДД, поле daily_day в «Run workflow») — сводка за тот день в любое
    время: с AT накануне до AT того дня (или до сейчас, если сегодня AT ещё не было)."""
    if forced := os.environ.get("DAILY_DAY", "").strip():
        end = datetime.combine(date.fromisoformat(forced), time(AT), tz)
        end = min(end, datetime.fromisoformat(now))
        start = datetime.combine(date.fromisoformat(forced) - timedelta(days=1), time(AT), tz)
        return forced, start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()
    local = datetime.fromisoformat(now).astimezone(tz)
    if not AT <= local.hour <= UNTIL:
        return None
    start = local.replace(hour=AT, minute=0, second=0, microsecond=0) - timedelta(days=1)
    return local.date().isoformat(), start.astimezone(timezone.utc).isoformat(), now


def pick(state: dict, since: str, now: str) -> list[tuple[str, list[str]]]:
    """Кандидаты в сводку: (сюжет, его новости за сутки) — о Сербии (не foreign), не регулярные сводки, не меньше
    MIN_OUTLETS изданий и MIN_SIDES основных сторон за сутки; по числу изданий, потом новостей. Не больше CANDIDATES."""
    out = []
    for sid, story in state["stories"].items():
        if state.get("serbia", {}).get(sid) == "foreign" or state.get("routine", {}).get(sid):
            continue
        urls = [u for u in story["urls"] if since <= state["items"][u]["seen"] <= now]
        outlets = {state["items"][u]["source"] for u in urls}
        sides = {state["items"][u]["section"] for u in urls} & set(SIDES)
        if len(outlets) >= MIN_OUTLETS and len(sides) >= MIN_SIDES:
            out.append((len(outlets), len(urls), sid, urls))
    out.sort(key=lambda x: x[:2], reverse=True)
    return [(sid, urls) for _, _, sid, urls in out[:CANDIDATES]]


def central(state: dict, vectors: dict, urls: list[str]) -> list[str]:
    """Новости по убыванию типичности для темы за сутки (ближе всех к среднему вектору); без вектора — в конце."""
    have = [u for u in urls if u in vectors]
    if not have:
        return list(urls)
    v = np.stack([vectors[u] for u in have]).astype(np.float32)
    order = [have[i] for i in np.argsort(-(v @ v.mean(axis=0)))]
    return order + [u for u in urls if u not in vectors]


def by_side(state: dict, vectors: dict, urls: list[str]) -> dict[str, list[str]]:
    """Сторона → её новости за сутки, самые типичные первыми, по одной на издание."""
    sides = {}
    for u in central(state, vectors, urls):
        it = state["items"][u]
        if it["section"] in SIDES and it["source"] not in {state["items"][x]["source"] for x in sides.get(it["section"], [])}:
            sides.setdefault(it["section"], []).append(u)
    return sides


def name_of(state: dict, sid: str, urls: list[str]) -> str:
    if name := state.get("names", {}).get(sid):
        return name
    it = state["items"][urls[0]]
    return it.get("what") or it["title"]


def yesterday_of(state: dict, day: str) -> dict[str, str]:
    """Сюжеты, что вчера вошли в сводку, и что о них было написано (what): state["daily"][вчера] — themes и answer
    (id T… ответа — номер в candidates). Нет вчерашней сводки — пусто."""
    prev = state.get("daily", {}).get((date.fromisoformat(day) - timedelta(days=1)).isoformat(), {})
    what = {}
    for t in prev.get("answer", {}).get("themes", []):
        n = t.get("id", "")[1:]
        if n.isdigit() and int(n) < len(prev.get("candidates", [])):
            what[prev["candidates"][int(n)]] = t.get("what", "")
    return {sid: what.get(sid, "") for sid in prev.get("themes", [])}


def request_of(state: dict, vectors: dict, themes: list[tuple[str, list[str]]], before: dict[str, str] | None = None) -> str:
    """Вход модели: темы с новостями по сторонам (заголовок перевода и «что произошло»); before — сюжеты вчерашней
    сводки с тем, что о них было написано: у такой темы yesterday — вчерашний текст (what)."""
    before = before or {}

    def line(u: str) -> str:
        it = state["items"][u]
        return f'{it["source"]}: {it["title"]}' + (f' — {it["what"]}' if it.get("what") else "")

    return json.dumps({"themes": [
        {"id": f"T{k}", "name": name_of(state, sid, urls), "outlets": len({state["items"][u]["source"] for u in urls}),
         **({"yesterday": before[sid] or True} if sid in before else {}),
         "sides": {side: [f"[{i}] {line(u)}" for i, u in enumerate(news[:SHOWN])]
                   for side, news in by_side(state, vectors, urls).items()}}
        for k, (sid, urls) in enumerate(themes)]}, ensure_ascii=False)


def resolve_picks(state: dict, vectors: dict, themes: list[tuple[str, list[str]]], answer: dict) -> None:
    """Номера заголовков из ответа модели → адреса новостей (t["picks"] — сторона → url): пост собирается из ответа и при
    повторной отправке, когда порядок новостей стороны (by_side) уже другой."""
    for t in answer.get("themes", []):
        n = t.get("id", "")[1:]
        if not (n.isdigit() and int(n) < len(themes)):
            continue
        sides = by_side(state, vectors, themes[int(n)][1])
        t["picks"] = {a["side"]: sides[a["side"]][a["pick"]] for a in t.get("sides", [])
                      if a.get("side") in sides and isinstance(a.get("pick"), int) and 0 <= a["pick"] < min(SHOWN, len(sides[a["side"]]))}


def numbers(text: str) -> list[str]:
    """Числа текста цифрами: «62 186», «7,5», «2027» → «62186», «75», «2027» (только цифры — форма записи не важна)."""
    return [re.sub(r"\D", "", m) for m in re.findall(r"\d{1,3}(?:[\s\u00a0]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?", text)]


def check_facts(state: dict, vectors: dict, themes: list[tuple[str, list[str]]], answer: dict) -> None:
    """Страховка от выдумок модели: предложение в what, где есть число, которого нет в том, что модель видела по теме
    (заголовки и пересказы, SHOWN на сторону, и название темы), — вычёркиваем; осталось пусто — тема идёт без текста,
    только с таблицей. Число — самая частая и самая заметная выдумка; имена по падежам не проверить. Вычеркнутое — в
    stderr, чтобы видеть, как часто модель выдумывает."""
    for t in answer.get("themes", []):
        n = t.get("id", "")[1:]
        if not (n.isdigit() and int(n) < len(themes)):
            continue
        sid, urls = themes[int(n)]
        seen = [state["items"][u] for news in by_side(state, vectors, urls).values() for u in news[:SHOWN]]
        source = numbers(" ".join([name_of(state, sid, urls)] + [f'{it["title"]} {it.get("what", "")}' for it in seen]))
        keep, dropped = [], []
        for sentence in re.split(r"(?<=[.!?])\s+", t.get("what", "").strip()):
            bad = [d for d in numbers(sentence) if not any(d in s for s in source)]
            (dropped if bad else keep).append(sentence)
        if dropped:
            print(f"Сводка дня: {t['id']} — вычеркнуто, чисел нет во входе: {dropped}", file=sys.stderr)
            t["what"] = " ".join(keep)


def drop_repeats(themes: list[tuple[str, list[str]]], answer: dict, before: dict[str, str]) -> None:
    """Тема, что была вчера, остаётся, только если модель назвала новый факт (new). Пустой new — тема уходит, как бы ни
    писала модель: решает не её настроение, а названный факт. Что сочла новым — в stderr, чтобы видеть, почему тема прошла."""
    keep = []
    for t in answer.get("themes", []):
        n = t.get("id", "")[1:]
        sid = themes[int(n)][0] if n.isdigit() and int(n) < len(themes) else None
        if sid in before:
            print(f"Сводка дня: {t['id']} вчерашняя, новое: {t.get('new') or '—'}", file=sys.stderr)
            if not t.get("new", "").strip():
                continue
        keep.append(t)
    answer["themes"] = keep


def chosen(themes: list[tuple[str, list[str]]], answer: dict) -> list[tuple[tuple[str, list[str]], dict]]:
    """Темы, которые выбрала модель, в её порядке (не больше TOP, без повторов и чужих id), с её текстами. Модель не
    выбрала ни одной — первые TOP кандидатов, без текстов."""
    out, seen = [], set()
    for t in answer.get("themes", []):
        n = t.get("id", "")[1:]
        if n.isdigit() and int(n) < len(themes) and n not in seen:
            seen.add(n)
            out.append((themes[int(n)], t))
    return out[:TOP] or [(theme, {}) for theme in themes[:TOP]]


def esc(text: str) -> str:
    """Текст для HTML Telegram: только &amp; &lt; &gt; — rich HTML знает лишь немногие именованные сущности."""
    return html.escape(text, quote=False)


def href(url: str) -> str:
    return esc(url).replace('"', "&quot;")


def plural(n: int, one: str, few: str, many: str) -> str:
    k = n % 100
    return one if k % 10 == 1 and k != 11 else few if 2 <= k % 10 <= 4 and not 12 <= k <= 14 else many


def side_name(side: str) -> str:
    return SIDE_NAMES[side].replace(" ", NBSP)


def date_of(day: str) -> str:
    d = datetime.fromisoformat(day)
    return f"{DAYS[d.weekday()]}, {d.day} {MONTHS[d.month - 1]}"


def headlines(state: dict, sides: dict[str, list[str]], t: dict) -> dict[str, str]:
    """Сторона → новость для таблицы: заголовок, который выбрала модель, без него — самая типичная новость стороны."""
    picks = t.get("picks", {})
    return {s: picks[s] if picks.get(s) in state["items"] else news[0] for s, news in sides.items()}


def compose_rich(state: dict, vectors: dict, picked: list, more: list[tuple[str, list[str]]], day: str) -> str:
    """Rich HTML поста (sendRichMessage): заголовок, темы с таблицей подачи, «Ещё N темы дня», ссылка на сайт."""
    # ссылка на сайт — наверху, под датой: внизу она терялась
    # заголовок — дата: «Сербия за день» уже в названии канала, а в ленте постов различаются только днём
    out = [f"<h1>{date_of(day).capitalize()}</h1>", f'<p><a href="{SITE}">Все темы дня на vestomat.rs</a></p>']
    # «Коротко» (день одной фразой) убран 26.11: повторял заголовки тем, что идут сразу под ним
    for k, ((sid, urls), t) in enumerate(picked):
        sides = by_side(state, vectors, urls)
        shown = headlines(state, sides, t)
        out.append(f"<h3>{k + 1}. {esc(name_of(state, sid, urls))}</h3>")
        if what := t.get("what", "").strip():
            out.append(f"<p>{esc(what)}</p>")
        rows = []
        for s in SIDES:
            if s in sides:
                u = shown[s]  # заголовок — как сторона назвала событие, со ссылкой на статью; толкований модели тут нет
                it = state["items"][u]
                # сторона — подписью под изданием: легенда внизу поста нужна была только раскрывшим таблицу
                rows.append(f'<tr><td><b>{esc(it["source"]).replace(" ", NBSP)}</b><br><i>{side_name(s)}</i></td>'
                            f'<td><a href="{href(u)}">{esc(it["title"])}</a></td></tr>')
            else:
                rows.append(f"<tr><td><i>{side_name(s)}</i></td><td><i>не писали</i></td></tr>")
        table = f"<table bordered striped compact>{''.join(rows)}</table>"
        if FOLD:
            out.append(f"<details><summary>Источники</summary>{table}</details>")
        else:
            out.append(table)
    if more:  # ссылка — CALM: самая типичная новость спокойных изданий, издания не повторяются; потом NEUTRAL
        used = set()

        def item(sid: str, urls: list[str]) -> str:
            order = central(state, vectors, urls)
            sides = by_side(state, vectors, urls)
            source = lambda x: state["items"][x]["source"]
            u = (next((x for x in order if source(x) in CALM and source(x) not in used), None)
                 or next((x for x in order if source(x) in CALM), None)
                 or next((sides[s][0] for s in NEUTRAL if s in sides), None) or order[0])
            used.add(source(u))
            n = len({state["items"][x]["source"] for x in urls})
            return (f'<li><a href="{href(u)}">{esc(name_of(state, sid, urls))}</a> '
                    f"<i>({n} {plural(n, 'издание', 'издания', 'изданий')})</i></li>")
        # свёрнуто, как таблицы подачи: хвост поста — не главное, но кому интересно — раскроет
        n = len(more)
        out.append(f"<hr/><details><summary>Ещё {n} {plural(n, 'тема', 'темы', 'тем')} дня</summary><ul>"
                   + "".join(item(sid, urls) for sid, urls in more) + "</ul></details>")
    out.append(f'<hr/><p><a href="{SITE}">vestomat.rs</a></p>')
    return "".join(out)


def compose(state: dict, vectors: dict, picked: list, day: str) -> str:
    """Простой вариант (HTML sendMessage, до LIMIT знаков) — если rich не прошёл: темы, что произошло, подача строкой
    по сторонам, ссылки. Тема без текста модели — только название и ссылки."""
    head = f"<b>{date_of(day).capitalize()}</b>"
    foot = f'Все темы дня — <a href="{SITE}">vestomat.rs</a>'
    blocks = []
    for k, ((sid, urls), t) in enumerate(picked):
        sides = by_side(state, vectors, urls)
        shown = headlines(state, sides, t)
        lines = [f"<b>{k + 1}. {esc(name_of(state, sid, urls))}</b>"]
        if what := t.get("what", "").strip():
            lines.append(esc(what))
        for s in SIDES:
            if s in sides:
                u = shown[s]
                lines.append(f'{esc(state["items"][u]["source"])}: <a href="{href(u)}">{esc(state["items"][u]["title"])}</a>')
        blocks.append("\n".join(lines))
    while len(blocks) > 1 and visible_len("\n\n".join([head, *blocks, foot])) > LIMIT:
        blocks.pop()
    return "\n\n".join([head, *blocks, foot])


def short_prompt() -> str:
    """SHORT_PROMPT и примеры тона из worker (KV "news-style", GET /daily). Они закрытые: репозиторий и логи сборки
    публичные, поэтому сами примеры не печатаем — только сколько их. Не пришли — хватит примеров в промпте."""
    examples = [e for e in ((translate.reports_api(None, "daily") or {}).get("examples") or []) if isinstance(e, str)]
    print(f"Сводка дня: примеров тона — {len(examples)}", file=sys.stderr)
    if not examples:
        return SHORT_PROMPT
    return (SHORT_PROMPT + "\n\nТак автор пишет в чате сам. Возьми отсюда голос: длину фраз, сухость, как устроена шпилька. "
            "Темы, факты, имена и сами шутки не бери и не цитируй:\n"
            + "\n".join(f"<сообщение>{e}</сообщение>" for e in examples))


def short_of(picked: list, state: dict, spend) -> str:
    """Короткая сводка (SHORT_PROMPT) по темам поста. Предложение с числом или статусом (SHORT_STATUS), которых нет во входе, — прочь (как check_facts).
    Модель не ответила или остановлена предохранителем — что произошло в двух главных темах, как в посте."""
    themes = [{"name": name_of(state, sid, urls), "what": t.get("what", "").strip()} for (sid, urls), t in picked]
    plain = " ".join([t["what"] for t in themes if t["what"]][:2])
    if not plain or not getattr(spend, "allowed", lambda _: True)("сводка"):
        return plain
    try:
        import anthropic

        content = json.dumps(themes, ensure_ascii=False)
        answer, usage = stories.ask_model(anthropic.Anthropic(max_retries=translate.API_RETRIES), short_prompt(), content,
                                          SHORT_SCHEMA, EFFORT, SHORT_MODEL, SHORT_PRICE)
        spend("сводка", usage)
    except Exception as exc:  # noqa: BLE001 — пост в канал важнее
        print(f"Сводка дня: короткая не написана — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
        return plain
    source = set(numbers(content))
    keep, dropped = [], []
    for sentence in re.split(r"(?<=[.!?])\s+", answer["text"].strip()):
        low = sentence.lower()
        known = all(d in source for d in numbers(sentence)) and all(w in content.lower() for w in SHORT_STATUS if w in low)
        (keep if known else dropped).append(sentence)
    if dropped:
        print(f"Сводка дня: короткая — вычеркнуто, числа или статуса нет во входе: {dropped}", file=sys.stderr)
    while len(keep) > 1 and len(" ".join(keep)) > SHORT_LIMIT:
        keep.pop()
    print(f"Сводка дня: короткая, ≈ ${usage['usd']:.3f}: {' '.join(keep)}", file=sys.stderr)
    return " ".join(keep) or plain


def visible_len(text: str) -> int:
    """Длина текста, как её считает Telegram: без тегов, сущности — одним знаком."""
    import re

    return len(html.unescape(re.sub(r"<[^>]+>", "", text)))


def post(state: dict, vectors: dict, now: str, tz, spend) -> None:
    """Сводка, если пора и за сегодня её ещё не отправили. Ошибка — в лог: сюжеты и сайт важнее."""
    try:
        _post(state, vectors, now, tz, spend)
    except Exception as exc:  # noqa: BLE001
        traceback.print_exc()
        print(f"Сводка дня: не отправлена — {type(exc).__name__}: {exc}"[:300], file=sys.stderr)


def _post(state: dict, vectors: dict, now: str, tz, spend) -> None:
    if not (when := window(now, tz)):
        return
    day, since, until = when
    done = state.setdefault("daily", {})
    for old in [d for d in done if d < (datetime.fromisoformat(day) - timedelta(days=KEEP_DAYS)).date().isoformat()]:
        del done[old]
    forced = bool(os.environ.get("DAILY_DAY", "").strip())  # ручной запуск — отправить ещё раз, хоть и отправляли
    # черновик ручного запуска — под своим ключом: иначе он затирал бы то, что реально ушло в канал (themes, answer), а
    # завтрашняя сводка сравнивает себя именно с ним (yesterday_of). 02.12 черновик за 1.12 стёр опубликованную сводку,
    # и ГАК вчерашней не нашлась. Черновик начинает с копии настоящей — ответ модели не спрашивается заново
    draft = forced and os.environ.get("DAILY_TO", "draft") != "channel"
    key = f"{day}~draft" if draft else day
    if draft and key not in done and day in done:
        done[key] = json.loads(json.dumps(done[day]))
    today = done.setdefault(key, {})
    if (today.get("sent") or today.get("skipped")) and not forced:
        return
    # ответ модели хранится: пост собирается из него заново при каждой отправке — правка оформления не стоит нового
    # запроса. Нет ответа (сводка до 26.11 — только текст) — спрашиваем
    reask = forced and os.environ.get("DAILY_REASK") == "true"  # ручной запуск с «спросить заново» — проверить промпт
    if today.get("v") != VERSION or reask:  # ответа нет или он для прежнего вида поста — спрашиваем
        themes = pick(state, since, until)
        if not themes:
            print("Сводка дня: тем за сутки нет", file=sys.stderr)
            return
        if not getattr(spend, "allowed", lambda _: True)("сводка"):  # предохранитель расходов (themes.model.spender)
            print("Сводка дня: остановлено предохранителем расходов", file=sys.stderr)
            return
        import anthropic

        client = anthropic.Anthropic(max_retries=translate.API_RETRIES)
        before = yesterday_of(state, day)
        answer, usage = stories.ask_model(client, PROMPT, request_of(state, vectors, themes, before),
                                          SCHEMA, EFFORT, MODEL, PRICE)
        spend("сводка", usage)
        picked_any = bool(answer.get("themes"))
        drop_repeats(themes, answer, before)
        if picked_any and not answer["themes"]:  # всё, что модель выбрала, уже было вчера, — день без сводки
            print("Сводка дня: нового со вчера нет, не публикуем", file=sys.stderr)
            if not forced:  # не спрашивать модель каждую сборку до полуночи; завтра сравнивать с последней вышедшей
                prev = done.get((date.fromisoformat(day) - timedelta(days=1)).isoformat(), {})
                today.update({k: prev[k] for k in ("answer", "candidates", "themes") if k in prev}, skipped=now)
            return
        resolve_picks(state, vectors, themes, answer)
        check_facts(state, vectors, themes, answer)
        today.update({"answer": answer, "candidates": [sid for sid, _ in themes], "since": since, "until": until,
                      "v": VERSION})
        print(f"Сводка дня: {len(chosen(themes, answer))} тем из {len(themes)} кандидатов, ≈ ${usage['usd']:.3f}",
              file=sys.stderr)
    # кандидаты — в прежнем порядке (номера T… в ответе модели — по нему); тему, которую состояние уже забыло, пропускаем
    stories_ = state["stories"]
    themes = [(sid, [u for u in stories_[sid]["urls"] if today["since"] <= state["items"][u]["seen"] <= today["until"]]
               if sid in stories_ else []) for sid in today["candidates"]]
    picked = [(th, t) for th, t in chosen(themes, today["answer"]) if th[1]]
    themes = [th for th in themes if th[1]]
    more = [th for th in themes if th[0] not in {sid for (sid, _), _ in picked}][:MORE]
    today["text"] = compose(state, vectors, picked, day)
    today["rich"] = compose_rich(state, vectors, picked, more, day)
    today["themes"] = [sid for (sid, _), _ in picked]
    if not today.get("short") or reask:
        today["short"] = short_of(picked, state, spend)
    # ручной запуск — черновиком в чат жалоб, если не отмечено «в канал» (DAILY_TO=channel): тогда worker правит
    # уже опубликованный пост, а не шлёт второй
    reply = translate.reports_api({"day": day, "text": today["text"], "rich": today["rich"], "again": forced,
                                   "draft": draft, "short": today["short"], "label": date_of(day)}, "daily")
    if reply and reply.get("ok"):
        today["sent"] = now
        today["to"] = reply.get("to")
        print(f"Сводка дня: {'уже была' if reply.get('already') else 'пост исправлен' if reply.get('edited') else 'отправлена'} — {reply.get('to')}"
              f"{', ' + reply['kind'] if reply.get('kind') else ''}"
              f"{' (rich не прошёл: ' + reply['rich_error'] + ')' if reply.get('rich_error') else ''}"[:400], file=sys.stderr)
    else:
        print(f"Сводка дня: worker не принял — {reply}"[:300] + ", пробуем следующей сборкой", file=sys.stderr)


if __name__ == "__main__":
    from pathlib import Path
    from zoneinfo import ZoneInfo

    root = Path(__file__).parent.parent
    state = json.loads(Path(sys.argv[1] if len(sys.argv) > 1 else root / "cache" / "stories.json").read_text("utf-8"))
    now = state.get("built") or datetime.now().astimezone().isoformat(timespec="seconds")
    tz = ZoneInfo("Europe/Belgrade")
    local = datetime.fromisoformat(now).astimezone(tz)
    start = local.replace(hour=AT, minute=0, second=0, microsecond=0)
    start -= timedelta(days=1 if local.hour >= AT else 2)
    themes = pick(state, start.astimezone(timezone.utc).isoformat(), now)
    vectors = {}  # без векторов: «типичные» — в порядке темы
    print(request_of(state, vectors, themes))
    fake = {"themes": [{"id": f"T{k}", "what": "(что произошло — напишет модель)",
                        "sides": [{"side": s, "pick": 0} for s in SIDES[:3]]} for k in range(len(themes))]}
    picked = chosen(themes, fake)
    more = [th for th in themes if th[0] not in {sid for (sid, _), _ in picked}][:MORE]
    text = compose(state, vectors, picked, local.date().isoformat())
    rich = compose_rich(state, vectors, picked, more, local.date().isoformat())
    print(f"\n{text}\n\n{visible_len(text)} знаков\n\n{rich}\n\n{visible_len(rich)} знаков rich", file=sys.stderr)
